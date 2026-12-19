import hashlib
import json
import os
import tempfile
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import requests

from . import cache, ffmpeg, providers
from .http import request
from .models import Error, ProviderError
from .naming import stem
from .output import Progress
from .resolver import resolve


def transfer(url, path, cfg, progress, *, audio=False):
    try:
        with request(url, cfg.timeout_read, stream=True) as r:
            if r.status_code in (403, 404):
                raise Error("E_EXPIRED", "Tautan media kedaluwarsa. Coba provider lain.")
            if r.status_code != 200:
                raise Error("E_PROVIDER", f"CDN HTTP {r.status_code}. Coba provider lain.")
            raw = r.headers.get("Content-Length")
            if raw is not None and (not raw.isdecimal() or len(raw) > 20):
                raise Error("E_IO", "Content-Length tidak valid. Coba lagi.")
            total = int(raw) if raw else None
            if total and total > cfg.max_bytes:
                raise Error("E_IO", "Ukuran melebihi max_bytes. Periksa konfigurasi.")
            size = 0
            with path.open("wb") as f:
                for chunk in r.iter_content(128 * 1024):
                    size += len(chunk)
                    if size > cfg.max_bytes:
                        raise Error("E_IO", "Ukuran melebihi max_bytes. Periksa konfigurasi.")
                    f.write(chunk)
                    progress.update(size, total)
            if not size or (total is not None and size != total):
                raise Error("E_IO", "Unduhan tidak lengkap. Coba lagi.")
            with path.open("rb") as f:
                head = f.read(32)
            if head[4:8] != b"ftyp" and not (
                audio
                and (
                    head.startswith(b"ID3")
                    or (len(head) > 1 and head[0] == 255 and head[1] & 224 == 224)
                )
            ):
                raise Error(
                    "E_PROVIDER", "CDN tidak memberikan media yang valid. Coba provider lain."
                )
    except requests.RequestException as e:
        raise Error("E_IO", "Transfer terputus. Periksa jaringan dan coba lagi.") from e
    finally:
        progress.finish()


def destination(folder, base, ext, sidecar):
    index = 0
    while True:
        suffix = f"-{index}" if index else ""
        path = folder / f"{base}{suffix}.{ext}"
        if not os.path.lexists(path) and not (
            sidecar and os.path.lexists(path.with_suffix(".json"))
        ):
            return path
        index += 1


def publish(part, path):
    # On Windows rename fails on collision. POSIX rename would overwrite.
    if os.name == "nt":
        part.rename(path)
    else:
        os.link(part, path)


def save(db, meta, source, binary, cfg, args, base, folder):
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".tkdl-") as tmp:
        part = Path(tmp) / "source.part"
        transfer(source, part, cfg, Progress(args.quiet), audio=bool(binary))
        if binary:
            audio = Path(tmp) / "audio.part"
            ffmpeg.convert(binary, part, audio)
            part = audio
        size = part.stat().st_size
        if size > cfg.max_bytes:
            raise Error("E_IO", "Hasil melebihi max_bytes. Periksa konfigurasi.")
        with part.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        side = Path(tmp) / "meta.part"
        if args.save_meta:
            side.write_text(
                json.dumps(asdict(meta), indent=2, ensure_ascii=False), encoding="utf-8"
            )
        while True:
            path = destination(folder, base, args.format, args.save_meta)
            try:
                publish(part, path)
                break
            except FileExistsError:
                continue
        if args.save_meta:
            publish(side, path.with_suffix(".json"))
        cache.record(db, meta.id, path, digest, size)
        return dict(path=str(path), bytes=size, sha256=digest)


def run(args, cfg):
    url, video_id = resolve(args.url, cfg.timeout_read)
    binary = ffmpeg.locate(cfg.ffmpeg_path) if args.format == "mp3" and not args.dry_run else None
    folder = cfg.output_dir.absolute()
    with closing(cache.connect(args.dry_run)) as db:
        for attempt in range(2):
            meta = providers.fetch(db, url, video_id, cfg, args)
            variant = meta.pick(hd=args.hd, watermark=args.wm)
            direct = args.format == "mp3" and meta.audio_url
            if not direct and not variant:
                raise ProviderError(
                    "E_PROVIDER", f"{meta.provider} tidak memiliki varian ini. Coba pilihan lain."
                )
            base = stem(meta, cfg.name_pattern)
            result = dict(
                canonical_url=url,
                video_id=video_id,
                provider=meta.provider,
                title=meta.title,
                author=meta.author,
                duration_s=meta.duration_s,
                variant="audio" if direct else variant.kind,
                format=args.format,
                dry_run=args.dry_run,
            )
            if args.dry_run:
                return dict(
                    result, path=str(destination(folder, base, args.format, args.save_meta))
                )
            try:
                return result | save(
                    db, meta, direct or variant.url, binary, cfg, args, base, folder
                )
            except Error as e:
                if e.code == "E_EXPIRED" and not args.no_cache:
                    cache.discard(db, video_id)
                if e.code != "E_EXPIRED" or attempt:
                    raise Error(e.code, f"{meta.provider} - {e}") from e
