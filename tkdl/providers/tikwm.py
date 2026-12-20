from ..http import request
from ..models import MediaMeta, Photo, ProviderError, Variant
from .base import Provider, failure, media_url

BASE = "https://www.tikwm.com"


def parse(payload):
    if not isinstance(payload, dict) or "code" not in payload:
        raise ProviderError("E_PROVIDER", "JSON TikWM tidak dikenali.")
    if payload["code"] != 0:
        raise failure(payload.get("msg", ""))
    try:
        data = payload["data"]
        variants, photos = [], []
        images = data.get("images")
        if images is not None and not isinstance(images, list):
            raise ValueError()
        if images:
            for index, image in enumerate(images, 1):
                url = media_url(image, BASE)
                if not url:
                    raise ValueError()
                photos.append(Photo(index, url))
        else:
            for key, kind in (("play", "mp4_nowm"), ("hdplay", "mp4_hd"), ("wmplay", "mp4_wm")):
                url = media_url(data.get(key), BASE)
                if url and not (key == "hdplay" and variants and variants[0].url == url):
                    variants.append(Variant(kind, url))
        video_id = str(data["id"])
        author = data["author"]["unique_id"]
        if (
            (not variants and not photos)
            or not video_id.isdecimal()
            or not isinstance(author, str)
            or not author
        ):
            raise ValueError()
        return MediaMeta(
            video_id,
            str(data.get("title") or ""),
            author,
            int(data["duration"]) if data.get("duration") is not None else None,
            media_url(data.get("cover"), BASE),
            variants,
            media_url(data.get("music"), BASE),
            "tikwm",
            "photo" if photos else "video",
            photos,
        )
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as e:
        raise ProviderError("E_PROVIDER", "Metadata TikWM tidak lengkap.") from e


class TikWM(Provider):
    name = "tikwm"
    priority = 1

    def fetch(self, canonical_url):
        with request(
            BASE + "/api/",
            self.timeout,
            provider=self.name,
            db=self.breaker.db if self.breaker else None,
            params={"url": canonical_url, "hd": 1},
        ) as r:
            if not r.ok:
                raise failure(f"HTTP {r.status_code}")
            try:
                return parse(r.json())
            except ValueError as e:
                raise ProviderError("E_PROVIDER", "JSON TikWM tidak valid.") from e
