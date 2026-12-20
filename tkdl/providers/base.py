from abc import ABC, abstractmethod
from urllib.parse import urljoin, urlsplit

from ..models import MediaMeta, ProviderError


def media_url(value, base):
    if not value:
        return None
    if isinstance(value, str):
        try:
            url = urljoin(base, value)
            parsed = urlsplit(url)
            if parsed.scheme == "https" and parsed.hostname and not parsed.username:
                return url
        except ValueError:
            pass
    raise ProviderError("E_PROVIDER", "URL media tidak valid.")


def failure(message):
    msg = str(message)[:200]
    for code, terms in [
        (
            "E_UNSUPPORTED_MEDIA",
            ("unsupported media", "photo not supported", "slideshow not supported"),
        ),
        ("E_PRIVATE", ("private", "deleted", "removed")),
        ("E_GEO", ("region", "country", "geo-block")),
        ("E_NOT_FOUND", ("not found", "does not exist", "couldn't find")),
        ("E_INPUT", ("invalid url", "invalid link")),
    ]:
        if any(t in msg.lower() for t in terms):
            return ProviderError(code, msg)
    return ProviderError("E_PROVIDER", msg or "Respons tidak dikenali.")


class Provider(ABC):
    name: str
    priority: int

    def __init__(self, timeout=60, breaker=None):
        self.timeout = timeout
        self.breaker = breaker

    def healthy(self):
        return self.breaker is None or self.breaker.available(self.name)

    @abstractmethod
    def fetch(self, canonical_url: str) -> MediaMeta: ...
