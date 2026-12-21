import base64
import io
from contextlib import closing
from copy import copy
from itertools import chain
from pathlib import Path

import requests
from PIL import Image, ImageOps

from . import cache, duplicates, history, photos
from .download import (
    allowed_variants,
    destination,
    metadata_stream,
    pick_source,
    unavailable,
    validate_options,
)
from .http import media_request
from .models import Error
from .naming import stem
from .resolver import resolve

THUMBNAIL_BYTES = 2 * 1024 * 1024
THUMBNAIL_PIXELS = 12_000_000
THUMBNAIL_SIZE = 320
THUMBNAIL_OUTPUT_BYTES = 128 * 1024


def thumbnail_data(url, timeout):
    content = io.BytesIO()
    with media_request(url, timeout, stream=True) as response:
        raw = response.headers.get("Content-Length")
        if response.status_code != 200 or (
            raw is not None and (not raw.isdecimal() or len(raw) > 20 or int(raw) > THUMBNAIL_BYTES)
        ):
            raise Error("E_IO", "Thumbnail tidak tersedia atau terlalu besar.")
        for chunk in response.iter_content(64 * 1024):
            if content.tell() + len(chunk) > THUMBNAIL_BYTES:
                raise Error("E_IO", "Thumbnail terlalu besar.")
            content.write(chunk)
    if raw is not None and content.tell() != int(raw):
        raise Error("E_IO", "Thumbnail tidak lengkap.")
    if not content.tell():
        raise Error("E_IO", "Thumbnail kosong.")
    data = content.getvalue()
    photos.verify(io.BytesIO(data), THUMBNAIL_PIXELS)
    with Image.open(io.BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image)
        image.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE))
        image = image.convert("RGB")
        for quality in (85, 70, 50):
            output = io.BytesIO()
            image.save(output, "JPEG", quality=quality)
            if output.tell() <= THUMBNAIL_OUTPUT_BYTES:
                return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode(
                    "ascii"
                )
    raise Error("E_IO", "Thumbnail tampilan terlalu besar.")


def get_thumbnail(meta, timeout):
    urls = [meta.cover_url]
    if meta.photos:
        urls.append(meta.photos[0].url)
    for url in dict.fromkeys(url for url in urls if url):
        try:
            return thumbnail_data(url, timeout)
        except (Error, OSError, ValueError, SyntaxError, requests.RequestException):
            continue
    return None


def previous_downloads(db, meta, cfg, args):
    records = []
    for entry in history.candidates(db, meta.id, limit=history.PAGE_MAX):
        records.append(
            {
                "history_id": entry["id"],
                "file_status": entry["file_status"],
                "matches_request": duplicates.matches_request(entry, meta, cfg, args),
                "verified": False,
                "path": entry["output_path"],
                "format": entry["output_format"],
                "created_at": entry["created_at"],
                "bytes": entry["bytes"],
                "legacy": entry["legacy"],
                "quality_status": (entry["result"] or {}).get("quality_status"),
            }
        )
    return records


def source_candidates(meta, args):
    candidates = []
    if args.format == "mp4":
        for _, variant in allowed_variants(meta, args):
            candidates.append(
                {
                    "provider": meta.provider,
                    "variant": variant.kind,
                    "width_hint": variant.width_hint,
                    "height_hint": variant.height_hint,
                    "bitrate_bps_hint": variant.bitrate_bps_hint,
                }
            )
    elif args.format == "photo":
        candidates.append({"provider": meta.provider, "variant": "photo"})
    else:
        kind, _ = pick_source(meta, args)
        candidates.append({"provider": meta.provider, "variant": kind})
    return candidates


def run(args, cfg, *, thumbnail=False):
    args = copy(args)
    validate_options(args)
    url, media_id, _ = resolve(args.url, cfg.timeout_read)
    checked, failures = [], []
    with closing(cache.connect()) as db:
        stream = metadata_stream(db, url, media_id, cfg, args, checked, failures)
        first = next(stream, None)
        if first is None:
            raise unavailable(failures)
        validate_options(args, first.media_type)
        chosen = None
        candidates = []
        variants_available = []
        audio_available = False
        for meta in chain((first,), stream):
            audio_available |= bool(meta.audio_url)
            variants_available.extend(
                {
                    "provider": meta.provider,
                    "variant": variant.kind,
                    "width_hint": variant.width_hint,
                    "height_hint": variant.height_hint,
                    "bitrate_bps_hint": variant.bitrate_bps_hint,
                }
                for variant in meta.variants
            )
            try:
                if args.format == "photo":
                    photos.validate_album(meta, cfg, args)
                plan = source_candidates(meta, args)
                if not plan:
                    raise Error("E_PROVIDER", "Provider tidak menyediakan varian yang diminta.")
            except Error as e:
                failures.append((meta.provider, e))
                continue
            if chosen is None:
                chosen = meta
            candidates.extend(plan)
            if args.format != "mp4" or args.quality == "standard":
                break
        if chosen is None:
            raise unavailable(failures)
        ext = args.format
        if args.format == "photo":
            ext = "zip" if args.photo_output == "zip" else ""
        folder = Path(history.output_root(cfg.output_dir))
        result = {
            "operation": "preview",
            "canonical_url": url,
            "video_id": media_id,
            "title": chosen.title,
            "author": chosen.author,
            "provider": chosen.provider,
            "media_type": chosen.media_type,
            "duration_s": chosen.duration_s,
            "format": args.format,
            "formats_available": (
                ["mp4", "mp3"]
                if chosen.media_type == "video"
                else ["photo", "mp3"]
                if audio_available
                else ["photo"]
            ),
            "audio_available": audio_available,
            "audio_extraction_unverified": chosen.media_type == "video",
            "photo_count": len(chosen.photos),
            "photos": [
                {"index": photo.index, "width_hint": photo.width, "height_hint": photo.height}
                for photo in chosen.photos
            ],
            "quality_requested": args.quality,
            "quality_status": "pending",
            "provider_metadata_only": True,
            "candidates": candidates,
            "variants_available": variants_available,
            "providers_checked": checked,
            "options": history.request_options(args, cfg),
            "path": str(
                destination(
                    folder,
                    stem(chosen, cfg.name_pattern),
                    ext,
                    args.save_meta and args.format != "photo",
                )
            ),
            "path_is_estimate": True,
            "previous_downloads": previous_downloads(db, chosen, cfg, args),
            "thumbnail": None,
            "warnings": [],
        }
        if failures:
            result["warnings"].append("PREVIEW_PARTIAL: Sebagian sumber tidak tersedia.")
    if thumbnail:
        result["thumbnail"] = get_thumbnail(chosen, cfg.timeout_read)
        if not result["thumbnail"]:
            result["warnings"].append("THUMBNAIL_UNAVAILABLE: Pratinjau gambar tidak tersedia.")
    return result
