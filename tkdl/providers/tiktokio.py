from bs4 import BeautifulSoup

from ..http import request
from ..models import MediaMeta, ProviderError, Variant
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
    if title is None or not links.get("mp4_nowm"):
        raise ProviderError("E_PROVIDER", "Struktur HTML TikTokio berubah.")
    audio = links.pop("audio", None)
    variants = [Variant(k, v) for k, v in links.items() if v]
    author, _, video_id = canonical_url.rsplit("/", 3)[1:]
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
