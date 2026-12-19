from dataclasses import dataclass
from typing import Literal


class Error(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.status = {"E_INPUT": 2, "E_IO": 4, "E_FFMPEG": 5}.get(code, 3)


class ProviderError(Error):
    pass


@dataclass(frozen=True)
class Variant:
    kind: Literal["mp4_nowm", "mp4_hd", "mp4_wm"]
    url: str
    ext: str = "mp4"


@dataclass(frozen=True)
class MediaMeta:
    id: str
    title: str
    author: str
    duration_s: int | None
    cover_url: str | None
    variants: list[Variant]
    audio_url: str | None
    provider: str

    def pick(self, *, hd=False, watermark=False):
        choices = (
            ["mp4_wm"] if watermark else (["mp4_hd", "mp4_nowm"] if hd else ["mp4_nowm", "mp4_hd"])
        )
        return next((v for k in choices for v in self.variants if v.kind == k), None)
