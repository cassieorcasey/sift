import secrets
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from threading import Lock

from .models import Error, MediaMeta

TTL = 600
CAPACITY = 32
THUMBNAIL_BATCH = 4


def stale(message="Galeri tidak berlaku lagi. Perbarui pratinjau sebelum memilih foto."):
    return Error("E_GALLERY_STALE", message)


@dataclass(frozen=True)
class GallerySnapshot:
    gallery_id: str
    canonical_url: str
    media_id: str
    provider: str
    meta: MediaMeta
    created_at: float

    def validate(self, url, media_id, provider):
        if (
            self.canonical_url != url
            or self.media_id != media_id
            or provider not in ("auto", self.provider)
            or self.meta.media_type != "photo"
        ):
            raise stale("URL atau provider berbeda dari galeri. Perbarui pratinjau.")


class GalleryRegistry:
    def __init__(self, ttl=TTL, capacity=CAPACITY, clock=time.monotonic):
        self.ttl = ttl
        self.capacity = capacity
        self.clock = clock
        self._lock = Lock()
        self._items = OrderedDict()
        self._active = set()

    def _expire(self, now):
        while self._items:
            oldest = next(iter(self._items.values()))
            if now - oldest.created_at < self.ttl:
                break
            self._items.popitem(last=False)

    def create(self, url, meta):
        if meta.media_type != "photo":
            raise Error("E_INPUT", "Galeri hanya tersedia untuk foto.")
        with self._lock:
            now = self.clock()
            self._expire(now)
            token = secrets.token_urlsafe(24)
            # Copy ordered sequences so later provider/cache updates cannot alter this snapshot.
            frozen_meta = replace(meta, photos=tuple(meta.photos), variants=tuple(meta.variants))
            snapshot = GallerySnapshot(token, url, meta.id, meta.provider, frozen_meta, now)
            self._items[token] = snapshot
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)
            return snapshot

    def get(self, gallery_id):
        if not isinstance(gallery_id, str):
            raise stale()
        with self._lock:
            self._expire(self.clock())
            snapshot = self._items.get(gallery_id)
            if snapshot is None:
                raise stale()
            return snapshot

    @contextmanager
    def thumbnail_batch(self, snapshot):
        token = snapshot.gallery_id
        with self._lock:
            if token in self._active:
                raise Error("E_BUSY", "Batch thumbnail galeri masih berjalan. Coba lagi nanti.")
            self._active.add(token)
        try:
            yield
        finally:
            with self._lock:
                self._active.discard(token)
