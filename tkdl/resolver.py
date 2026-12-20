import re
from urllib.parse import urljoin, urlsplit

from .http import request
from .models import Error, ProviderError


def resolve(value, timeout=60):
    value = value.strip()
    url = value if "://" in value else "https://" + value
    for step in range(6):
        try:
            parsed = urlsplit(url)
            host = parsed.hostname
            valid = parsed.scheme in ("https", "http") and parsed.netloc.lower() == host
        except ValueError:
            valid = False
        if not valid or host not in (
            "tiktok.com",
            "www.tiktok.com",
            "m.tiktok.com",
            "vm.tiktok.com",
            "vt.tiktok.com",
        ):
            break
        path = parsed.path.rstrip("/")
        short = host in ("vm.tiktok.com", "vt.tiktok.com")
        match = re.fullmatch(r"/@([\w.-]+)/(video|photo)/([0-9]{1,25})", path, re.ASCII)
        if match and not short:
            return "https://www.tiktok.com" + path, match[3], match[2]
        if not re.fullmatch(r"/[A-Za-z0-9_-]+" if short else r"/t/[A-Za-z0-9_-]+", path):
            break
        try:
            with request(
                "https://" + host + parsed.path, timeout, allow_redirects=False, stream=True
            ) as r:
                if not r.is_redirect:
                    raise Error(
                        "E_RESOLVE",
                        "TikTok tidak mengalihkan tautan. Gunakan URL postingan lengkap.",
                    )
                url = urljoin(url, r.headers["Location"])
        except ProviderError as e:
            raise Error("E_RESOLVE", f"TikTok gagal diakses. Gunakan URL lengkap. {e}") from e
    raise Error(
        "E_RESOLVE" if step else "E_INPUT",
        "Gunakan URL TikTok /@nama/video/ID, /@nama/photo/ID atau tautan pendek TikTok.",
    )
