import re
import unicodedata


def slug(text):
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_text).strip("_")[:60].rstrip("_")


def stem(meta, pattern):
    title = slug(meta.title) if pattern == "title" else ""
    if title and not re.fullmatch(r"CON|PRN|AUX|NUL|COM\d|LPT\d", title, re.I):
        return title
    return f"{slug(meta.author) or 'video'}-{meta.id}"
