import re

from bs4 import BeautifulSoup

from ..http import request
from ..models import MediaMeta, Photo, ProviderError, Variant
from .base import Provider, failure, media_url

BASE = "https://tiktokio.com/"
LABELS = {
    "download without watermark": "mp4_nowm",
    "download without watermark (hd)": "mp4_hd",
    "download watermark": "mp4_wm",
    "download mp3": "audio",
}


def parse(html, canonical_url):
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one(".tk-result-content")  # rapuh: kontainer hasil
    if not root:
        raise failure(soup.get_text(" ", strip=True))
    title = root.select_one(".video-info h3")  # rapuh: judul
    cover = root.select_one(".video-info img[src]")  # rapuh: thumbnail
    links = {}
    for a in root.select(".download-links a.download-btn[href]"):  # rapuh: tombol dan label
        kind = LABELS.get(" ".join(a.stripped_strings).lower())
        if kind:
            links[kind] = media_url(a["href"], BASE)
    author, _, video_id = canonical_url.rsplit("/", 3)[1:]
    audio = links.pop("audio", None)
    grid = root.select_one(".video-info .images-grid")
    if grid is not None:
        photos = []
        for index, item in enumerate(grid.select(".image-item"), 1):
            buttons = item.select("a.download-btn[href]")
            if len(buttons) != 1 or not re.fullmatch(
                f"download image {index}", " ".join(buttons[0].stripped_strings).lower()
            ):
                raise ProviderError("E_PROVIDER", "Urutan album TikTokio tidak lengkap.")
            url = media_url(buttons[0]["href"], BASE)
            if not url:
                raise ProviderError("E_PROVIDER", "Tautan gambar TikTokio tidak tersedia.")
            photos.append(Photo(index, url))
        if not photos:
            raise ProviderError("E_PROVIDER", "Daftar foto TikTokio kosong.")
        return MediaMeta(
            video_id,
            title.get_text(strip=True) if title else "",
            author.lstrip("@"),
            None,
            None,
            [],
            audio,
            "tiktokio",
            "photo",
            photos,
        )
    if "/photo/" in canonical_url:
        raise ProviderError("E_UNSUPPORTED_MEDIA", "TikTokio tidak menyediakan unduhan album.")
    if title is None or not links.get("mp4_nowm"):
        raise ProviderError("E_PROVIDER", "Struktur HTML TikTokio berubah.")
    variants = [Variant(k, v) for k, v in links.items() if v]
    return MediaMeta(
        video_id,
        title.get_text(strip=True),
        author.lstrip("@"),
        None,
        media_url(cover["src"], BASE) if cover else None,
        variants,
        audio,
        "tiktokio",
    )


class TikTokio(Provider):
    name = "tiktokio"
    priority = 2

    def fetch(self, canonical_url):
        with request(
            BASE + "api-tik/html",
            self.timeout,
            provider=self.name,
            db=self.breaker.db if self.breaker else None,
            method="POST",
            headers={"Referer": BASE},
            json={"prefix": "tiktokio.com", "vid": canonical_url},
        ) as r:
            if not r.ok:
                raise failure(f"HTTP {r.status_code}")
            return parse(r.content.decode("utf-8", "replace"), canonical_url)
