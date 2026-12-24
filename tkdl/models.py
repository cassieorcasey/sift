from dataclasses import dataclass, field
from typing import Literal


class Error(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.status = {
            "E_INPUT": 2,
            "E_REFERENCE": 2,
            "E_INTEGRITY": 4,
            "E_FORMAT": 2,
            "E_SELECTION": 2,
            "E_IO": 4,
            "E_FFMPEG": 5,
        }.get(code, 3)


class ProviderError(Error):
    pass


@dataclass(frozen=True)
class Variant:
    kind: Literal["mp4_nowm", "mp4_hd", "mp4_wm"]
    url: str
    ext: str = "mp4"
    width_hint: int | None = None
    height_hint: int | None = None
    bitrate_bps_hint: int | None = None


@dataclass(frozen=True)
class Photo:
    index: int
    url: str
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class VideoQuality:
    width: int
    height: int
    fps: float | None
    bitrate_bps: int | None
    codec: str | None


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
    media_type: Literal["video", "photo"] = "video"
    photos: list[Photo] = field(default_factory=list)

    def __post_init__(self):
        if self.media_type == "photo":
            if not self.photos or any(
                photo.index != index or not photo.url for index, photo in enumerate(self.photos, 1)
            ):
                raise ValueError("Daftar foto tidak lengkap.")
        elif self.media_type != "video" or not any(v.url for v in self.variants):
            raise ValueError("Daftar varian video tidak lengkap.")

    def pick(self, *, hd=False, watermark=False):
        choices = (
            ["mp4_wm"] if watermark else (["mp4_hd", "mp4_nowm"] if hd else ["mp4_nowm", "mp4_hd"])
        )
        return next((v for k in choices for v in self.variants if v.kind == k), None)
