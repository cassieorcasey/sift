import hashlib
import ipaddress
import socket
import threading
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import HTTPError

from .models import ProviderError

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_locks = {p: threading.Lock() for p in ("tikwm", "tiktokio")}
_next = {}


def throttle(provider, delay=0, db=None):
    if provider not in _locks:
        return
    interval = 1 if provider == "tikwm" else 2
    if db is not None:
        # Check again after sleeping so a concurrent Retry-After takes precedence.
        while True:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT next_at FROM rate_limits WHERE provider=?", (provider,)
                ).fetchone()
                now = time.time()
                ready = row[0] if row else now
                if delay or ready <= now:
                    db.execute(
                        "INSERT OR REPLACE INTO rate_limits VALUES(?,?)",
                        (provider, max(ready, now + (delay or interval))),
                    )
                    return
            time.sleep(ready - now)
    with _locks[provider]:
        now = time.monotonic()
        if delay:
            _next[provider] = max(_next.get(provider, 0), now + delay)
            return
        time.sleep(max(0, _next.get(provider, 0) - now))
        _next[provider] = time.monotonic() + interval


def retry_after(value):
    try:
        return int(value)
    except ValueError:
        try:
            return parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            return 0


def request(url, timeout, *, provider=None, db=None, method="GET", session=None, **kwargs):
    headers = {"User-Agent": UA, "Accept-Encoding": "identity", **kwargs.pop("headers", {})}
    send = session.request if session else requests.request
    for delay in (1, 3, None):
        throttle(provider, db=db)
        try:
            r = send(method, url, headers=headers, timeout=(10, timeout), **kwargs)
        except requests.Timeout:
            if delay is None:
                raise ProviderError("E_PROVIDER", "Waktu tunggu habis. Coba lagi nanti.") from None
            time.sleep(delay)
            continue
        except requests.RequestException as e:
            raise ProviderError(
                "E_PROVIDER", f"Koneksi gagal ({type(e).__name__}). Periksa jaringan."
            ) from e
        if r.status_code != 429 and not 500 <= r.status_code < 600:
            return r
        r.close()
        wait = retry_after(r.headers.get("Retry-After", ""))
        if wait > 0:
            throttle(provider, wait, db)
        if delay is None:
            raise ProviderError("E_PROVIDER", f"HTTP {r.status_code}. Coba lagi nanti.")
        time.sleep(max(delay, wait))


def validate_media_target(url):
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            raise ValueError()
        addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(item[4][0]) for item in addresses]
        if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
            raise ValueError()
        return parsed.hostname, tuple(dict.fromkeys(str(ip) for ip in ips))
    except (OSError, ValueError) as e:
        raise ProviderError(
            "E_IO", "Tujuan HTTPS media tidak valid atau tidak dapat diakses."
        ) from e


class MediaAdapter(HTTPAdapter):
    """Connect to a validated address while verifying TLS for the original hostname."""

    def __init__(self, hostname, addresses):
        self.hostname = hostname
        self.addresses = addresses
        self.address = addresses[0]
        super().__init__()

    def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
        host, options = self.build_connection_pool_key_attributes(request, verify, cert)
        host["host"] = self.address
        options.update(server_hostname=self.hostname, assert_hostname=self.hostname)
        return self.poolmanager.connection_from_host(**host, pool_kwargs=options)

    def send(self, request, **kwargs):
        for address in self.addresses:
            self.address = address
            try:
                return super().send(request, **kwargs)
            except requests.ConnectionError as e:
                error = e
        raise error


class MediaResponse:
    def __init__(self, response, timeout, effective_url=None):
        self.response = response
        self.status_code = response.status_code
        self.headers = response.headers
        self.timeout = timeout
        self.effective_url_sha256 = url_digest(effective_url) if effective_url else None

    def iter_content(self, chunk_size):
        if self.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ProviderError(
                "E_IO", "CDN memberikan encoding media yang tidak dapat diverifikasi."
            )
        checkpoint = time.monotonic()
        accumulated = 0
        try:
            # read1 yields available data instead of waiting for a full chunk.
            while chunk := self.response.raw.read1(chunk_size, decode_content=False):
                accumulated += len(chunk)
                now = time.monotonic()
                if accumulated >= chunk_size:
                    checkpoint, accumulated = now, 0
                elif now - checkpoint >= self.timeout:
                    raise ProviderError("E_IO", "Transfer CDN terlalu lambat. Coba lagi nanti.")
                yield chunk
        except (HTTPError, OSError) as e:
            raise ProviderError("E_IO", "Transfer CDN terputus. Coba lagi nanti.") from e


def url_digest(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


@contextmanager
def media_request(
    url,
    timeout,
    *,
    stream=True,
    range_start: int | None = None,
    if_range: str | None = None,
    effective_url_sha256: str | None = None,
):
    if range_start is not None and (
        type(range_start) is not int
        or range_start <= 0
        or not isinstance(if_range, str)
        or not if_range.startswith('"')
        or not if_range.endswith('"')
        or "\r" in if_range
        or "\n" in if_range
        or not isinstance(effective_url_sha256, str)
        or len(effective_url_sha256) != 64
    ):
        raise ProviderError("E_IO", "Parameter Range internal tidak valid.")
    for _ in range(6):
        hostname, addresses = validate_media_target(url)
        headers = {"Host": urlsplit(url).netloc}
        if range_start is not None and url_digest(url) == effective_url_sha256:
            headers.update(Range=f"bytes={range_start}-", **{"If-Range": if_range})
        # A proxy or second DNS lookup could bypass the validated address.
        with requests.Session() as session:
            session.trust_env = False
            session.mount("https://", MediaAdapter(hostname, addresses))
            with request(
                url,
                timeout,
                stream=stream,
                allow_redirects=False,
                session=session,
                headers=headers,
            ) as response:
                if not response.is_redirect:
                    yield MediaResponse(response, timeout, url)
                    return
                url = urljoin(url, response.headers["Location"])
    raise ProviderError("E_IO", "Terlalu banyak pengalihan CDN.")
