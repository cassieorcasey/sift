import threading
import time
from email.utils import parsedate_to_datetime

import requests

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


def request(url, timeout, *, provider=None, db=None, method="GET", **kwargs):
    headers = {"User-Agent": UA, "Accept-Encoding": "identity", **kwargs.pop("headers", {})}
    for delay in (1, 3, None):
        throttle(provider, db=db)
        try:
            r = requests.request(method, url, headers=headers, timeout=(10, timeout), **kwargs)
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
