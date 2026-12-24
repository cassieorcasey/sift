import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from copy import copy
from dataclasses import asdict, dataclass
from itertools import chain
from pathlib import Path

import requests

from . import (
    audit,
    cache,
    duplicates,
    ffmpeg,
    fidelity,
    gallery,
    history,
    inspection,
    photos,
    providers,
    quality,
    resume,
)
from .history import file_info
from .http import media_request as request
from .models import Error, MediaMeta, Variant, VideoQuality
from .naming import stem
from .output import Progress
from .resolver import resolve


def transfer(url, path, cfg, progress, *, audio=False, image=False, video=None):
    if video is not None:
        try:
            return resume.transfer(request, url, path, cfg, progress, *video)
        except requests.RequestException as e:
            raise Error("E_IO", "Transfer terputus.") from e
        finally:
            progress.finish()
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
            if image:
                return
            with path.open("rb") as f:
                head = f.read(32)
            if head[4:8] != b"ftyp" and not (
                audio
                and (
                    head.startswith(b"ID3")
                    or (len(head) > 1 and head[0] == 255 and head[1] & 224 == 224)
                )
            ):
                raise Error("E_IO", "CDN tidak memberikan media yang valid. Coba provider lain.")
    except requests.RequestException as e:
        raise Error("E_IO", "Transfer terputus. Periksa jaringan dan coba lagi.") from e
    finally:
        progress.finish()


def video_transfer(source, part, cfg, args, meta, variant, folder):
    enabled = cfg.resume_enabled if getattr(args, "resume", None) is None else args.resume
    stats = transfer(
        source,
        part,
        cfg,
        Progress(args.quiet),
        video=(meta.id, meta.provider, variant, folder, enabled),
    )
    return (
        stats
        if stats is not None
        else resume.summary(enabled) | {"network_bytes": part.stat().st_size}
    )


def add_transfer(result, stats):
    result.update(
        selection_mode="automatic",
        selected_candidate_id=None,
        recommended_candidate_id=None,
        transfer=stats,
    )
    if stats and stats["restart_count"]:
        result["warnings"].append("RESUME_RESTARTED")


def destination(folder, base, ext, sidecar):
    index = 0
    while True:
        suffix = f"-{index}" if index else ""
        path = folder / f"{base}{suffix}{'.' + ext if ext else ''}"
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


def result_for(url, meta, args, variant):
    return {
        "canonical_url": url,
        "video_id": meta.id,
        "provider": meta.provider,
        "title": meta.title,
        "author": meta.author,
        "duration_s": meta.duration_s,
        "media_type": meta.media_type,
        "variant": variant,
        "format": args.format,
        "dry_run": args.dry_run,
        "warnings": [],
    }


def write_metadata(path, meta, result):
    # Preserve meaningful provider metadata without leaking signed media URLs.
    data = {
        "id": meta.id,
        "available_variants": [v.kind for v in meta.variants],
        "audio_available": bool(meta.audio_url),
        **result,
    }
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def publication_error(path, error):
    failure = Error("E_IO", f"Hasil sudah dibuat di {path}, tetapi pencatatan gagal ({error}).")
    failure.path = path
    return failure


def publish_file(
    db,
    meta,
    part,
    folder,
    base,
    cfg,
    args,
    result,
    *,
    photo_info=None,
    journal=None,
    expected_sha256=None,
):
    info = photo_info or file_info(part)
    if expected_sha256 and info["sha256"] != expected_sha256:
        raise Error("E_COMPARISON_STALE", "Hash kandidat berubah sebelum publikasi.")
    extension = photo_info["extension"] if photo_info else args.format
    with duplicates.publication_lock(meta.id, folder):
        existing = duplicates.find(db, meta, cfg, args, info["sha256"])
        if existing and args.format == "mp4":
            reused = duplicates.reused_result(
                existing, args, "content_identical", result["canonical_url"]
            )
            reused.update(result)
            if args.quality == "source":
                fidelity.verify(reused, Path(reused["path"]))
            snapshot = {k: v for k, v in reused.items() if k in history.RESULT_FIELDS}
            with db:
                db.execute(
                    "UPDATE history_entries SET result_json=?,provider=?,variant=? WHERE id=?",
                    (json.dumps(snapshot), meta.provider, result["variant"], existing["id"]),
                )
            return reused
        if existing:
            return duplicates.reused_result(
                existing, args, "content_identical", result["canonical_url"]
            )
        while True:
            path = destination(folder, base, extension, args.save_meta)
            if journal:
                journal(path, info["sha256"])
            try:
                publish(part, path)
                break
            except FileExistsError:
                continue
        result.update(path=str(path), bytes=info["bytes"], sha256=info["sha256"])
        if args.quality == "source":
            fidelity.verify(result, path)
        duplicates.downloaded_result(result, args)
        role = "photo" if photo_info else "video" if args.format == "mp4" else "audio"
        members = [info | {"name": path.name, "role": role}]
        if photo_info:
            result["files"] = list(members)
        try:
            if args.save_meta:
                side = part.with_name("meta.part")
                write_metadata(side, meta, result)
                side_info = file_info(side)
                output_side = path.with_suffix(".json")
                publish(side, output_side)
                members.append(side_info | {"name": output_side.name, "role": "metadata"})
            result["history_id"] = history.record_result(
                db, result, args, cfg, members, info["sha256"]
            )
        except (sqlite3.Error, OSError) as e:
            raise publication_error(path, e) from e
        return result


def refresh(db, url, meta, cfg, args):
    if not args.no_cache:
        cache.discard(db, meta.id, meta.provider)
    updated = providers.fetch_one(db, url, meta.id, cfg, args, meta.provider, refresh=True)
    if updated.media_type != meta.media_type:
        if args.photo_selection is not None:
            raise gallery.stale()
        raise Error("E_PROVIDER", "Jenis postingan berubah saat penyegaran metadata.")
    if args.photo_selection is not None and tuple(photo.url for photo in updated.photos) != tuple(
        photo.url for photo in meta.photos
    ):
        raise gallery.stale("Daftar foto sumber berubah. Perbarui pratinjau sebelum memilih ulang.")
    return updated


def invalidate(db, meta, args):
    if not args.no_cache:
        cache.discard(db, meta.id, meta.provider)


def pick_source(meta, args):
    if args.format == "mp3" and meta.audio_url:
        return "audio", meta.audio_url
    if args.format == "mp3" and meta.media_type == "photo":
        raise Error("E_NO_AUDIO", "Soundtrack album tidak tersedia.")
    variant = meta.pick(hd=args.quality == "hd", watermark=args.wm)
    if variant:
        return variant.kind, variant.url
    raise Error("E_PROVIDER", "Provider tidak menyediakan varian yang diminta.")


def quality_fields(args, status, measured=None, checked=0, verified=0):
    return {
        "quality_requested": args.quality,
        "quality_status": status,
        "quality": asdict(measured) if measured else None,
        "candidates_checked": checked,
        "candidates_verified": verified,
        "provider_scope": args.provider,
    }


def save_single(db, url, meta, cfg, args, folder, binary, probe_binary, checked):
    kind, source = pick_source(meta, args)
    result = result_for(url, meta, args, kind)
    base = stem(meta, cfg.name_pattern)
    if args.dry_run:
        if args.format == "mp4":
            result.update(quality_fields(args, "pending"))
        return result | {"path": str(destination(folder, base, args.format, args.save_meta))}
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".tkdl-") as tmp:
        part = Path(tmp) / "source.part"
        if args.format == "mp4":
            stats = video_transfer(source, part, cfg, args, meta, kind, folder)
            add_transfer(result, stats)
        else:
            transfer(source, part, cfg, Progress(args.quiet), audio=bool(binary))
        if binary:
            audio = Path(tmp) / "audio.part"
            ffmpeg.convert(binary, part, audio)
            part = audio
        if part.stat().st_size > cfg.max_bytes:
            raise Error("E_IO", "Hasil melebihi max_bytes.")
        if args.format == "mp4":
            measured = None
            if probe_binary:
                try:
                    measured = quality.probe(probe_binary, part, cfg.probe_timeout)
                except Error:
                    pass
            result.update(
                quality_fields(
                    args,
                    "verified" if measured else "unverified",
                    measured,
                    1,
                    int(measured is not None),
                )
            )
            if not measured:
                result["warnings"].append(
                    "QUALITY_UNVERIFIED: Resolusi aktual belum diperiksa."
                    if args.quality == "standard"
                    else "QUALITY_UNVERIFIED: FFprobe tidak tersedia; HD mengikuti label provider."
                )
        if args.format == "mp4":
            profile = frame = None
            if getattr(args, "audit", False):
                profile = inspection.inspect(probe_binary, part, cfg)
                frame = audit.deep(args.audit_binary, part, profile, cfg)
            audit.fields(result, profile, frame)
            args.verified_candidate = True
        result["providers_checked"] = list(checked)
        return publish_file(db, meta, part, folder, base, cfg, args, result)


def save_album(db, url, meta, cfg, args, folder, checked):
    args = copy(args)
    selected = photos.prepare_selection(meta, cfg, args)
    base = stem(meta, cfg.name_pattern)
    result = result_for(url, meta, args, "photo") | {
        "photo_output": args.photo_output,
        "photo_total": len(meta.photos),
        "selected_photos": args.selected_photos,
        "photo_count": len(selected),
        "audio_included": args.with_audio,
        "providers_checked": list(checked),
    }
    single = args.photo_output == "file"
    if single:
        base += f"-{selected[0].index:03d}"
    ext = "zip" if args.photo_output == "zip" else ""
    if args.dry_run:
        result["path"] = str(destination(folder, base, ext, single and args.save_meta))
        if single:
            result["extension_pending"] = True
        return result
    if args.duplicate == "reuse":
        with duplicates.publication_lock(meta.id, folder):
            existing = duplicates.find(db, meta, cfg, args)
            if existing:
                return duplicates.reused_result(existing, args, "previous_verified", url)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".tkdl-") as tmp:
        staging = Path(tmp)
        files = photos.stage(meta, staging, cfg, args, transfer, file_info, selected=selected)
        result.update(files=files, bytes=sum(f["bytes"] for f in files), sha256=None)
        if single:
            return publish_file(
                db,
                meta,
                staging / files[0]["name"],
                folder,
                base,
                cfg,
                args,
                result,
                photo_info=files[0],
            )
        content_digest = duplicates.album_fingerprint(files)
        duplicates.downloaded_result(result, args)
        members = list(files)
        if args.save_meta:
            write_metadata(staging / "metadata.json", meta, result)
            members.append(file_info(staging / "metadata.json") | {"role": "metadata"})
        if ext:
            archive = photos.make_zip(staging, files, args.save_meta)
            info = file_info(archive)
        with duplicates.publication_lock(meta.id, folder):
            existing = duplicates.find(db, meta, cfg, args, content_digest)
            if existing:
                return duplicates.reused_result(existing, args, "content_identical", url)
            if ext:
                return publish_zip(
                    db,
                    archive,
                    info,
                    folder,
                    base,
                    cfg,
                    args,
                    result,
                    members,
                    content_digest,
                )
            return publish_folder(
                db, staging, folder, base, cfg, args, result, members, content_digest
            )


def publish_zip(db, archive, info, folder, base, cfg, args, result, members, content_digest):
    while True:
        path = destination(folder, base, "zip", False)
        try:
            publish(archive, path)
            break
        except FileExistsError:
            continue
    result.update(path=str(path), bytes=info["bytes"], sha256=info["sha256"])
    try:
        archive_info = info | {"name": path.name, "role": "archive"}
        result["history_id"] = history.record_result(
            db, result, args, cfg, [archive_info, *members], content_digest
        )
    except (sqlite3.Error, OSError) as e:
        raise publication_error(path, e) from e
    return result


def publish_folder(db, staging, folder, base, cfg, args, result, members, content_digest):
    while True:
        path = destination(folder, base, "", False)
        try:
            path.mkdir(exist_ok=False)
            break
        except FileExistsError:
            continue
    marker = path / ".sift-incomplete"
    try:
        marker.touch(exist_ok=False)
        for member in staging.iterdir():
            member.rename(path / member.name)
    except BaseException:
        shutil.rmtree(path)
        raise
    result["path"] = str(path)
    try:
        result["history_id"] = history.record_result(db, result, args, cfg, members, content_digest)
        marker.unlink()
    except (sqlite3.Error, OSError) as e:
        raise publication_error(path, e) from e
    return result


def validate_options(args, media_type=None):
    if getattr(args, "compare", False):
        if args.quality not in (None, "source") or args.format not in ("auto", "mp4"):
            raise Error("E_INPUT", "Comparison memerlukan MP4 Source.")
        if args.photo_output or args.with_audio or args.photo_selection is not None:
            raise Error("E_INPUT", "Comparison hanya menerima opsi video.")
        args.quality = "source"
        args.format = "mp4"
    if args.reference is not None and args.quality != "source":
        raise Error("E_INPUT", "--reference membutuhkan --quality source.")
    if args.require_original and not args.reference:
        raise Error("E_INPUT", "--require-original membutuhkan --reference.")
    if args.quality == "source" and media_type == "photo":
        raise Error("E_FORMAT", "Source hanya berlaku untuk video.")
    if args.hd and args.quality not in (None, "hd"):
        raise Error("E_INPUT", "--hd hanya dapat digabungkan dengan --quality hd.")
    if args.hd:
        args.quality = "hd"
    if media_type:
        if args.photo_selection is not None and media_type != "photo":
            raise Error("E_INPUT", "--photos hanya berlaku untuk postingan foto.")
        if args.format == "auto":
            args.format = "photo" if media_type == "photo" else "mp4"
        if (args.format == "photo" and media_type != "photo") or (
            args.format == "mp4" and media_type != "video"
        ):
            raise Error("E_FORMAT", "Format tidak cocok dengan jenis postingan.")
        if getattr(args, "conditional_options", False):
            if args.format != "mp4":
                args.quality, args.wm = None, False
            if args.format != "photo":
                args.photo_output, args.with_audio = None, False
    if args.format not in ("auto", "mp4") and (
        getattr(args, "audit", False) or getattr(args, "resume", None) is not None
    ):
        raise Error("E_INPUT", "Audit dan resume hanya berlaku untuk MP4.")
    if args.format not in ("auto", "mp4") and (args.quality is not None or args.wm):
        raise Error("E_INPUT", "Kualitas dan watermark hanya berlaku untuk MP4.")
    if args.format not in ("auto", "photo") and (args.photo_output is not None or args.with_audio):
        raise Error("E_INPUT", "Output dan soundtrack album hanya berlaku untuk foto.")
    if args.format not in ("auto", "photo") and args.photo_selection is not None:
        raise Error("E_INPUT", "--photos hanya berlaku untuk foto.")
    if media_type:
        if args.format == "mp4":
            args.quality = args.quality or "standard"


def metadata_stream(db, url, media_id, cfg, args, checked, failures):
    actual_type = None
    for name in providers.names_for(cfg, args):
        checked.append(name)
        try:
            meta = providers.fetch_one(db, url, media_id, cfg, args, name)
            if actual_type and actual_type != meta.media_type:
                raise Error("E_PROVIDER", "Jenis postingan berbeda antarprovider.")
        except Error as e:
            failures.append((name, e))
            if actual_type is None and e.code in {"E_PRIVATE", "E_GEO", "E_INPUT"}:
                break
            continue
        actual_type = meta.media_type
        yield meta


def unavailable(failures):
    if not failures:
        return Error("E_PROVIDER", "Tidak ada sumber media yang sesuai.")
    relevant = [(name, error) for name, error in failures if error.code != "E_PROVIDERS_DOWN"]
    if not relevant:
        return Error("E_PROVIDERS_DOWN", "Semua provider ditangguhkan. Coba lagi dalam 5 menit.")
    code = relevant[-1][1].code
    if any(error.code == "E_NO_AUDIO" for _, error in relevant):
        code = "E_NO_AUDIO"
    return Error(code, "; ".join(f"{name} ({error})" for name, error in relevant))


def allowed_variants(meta, args):
    indexed = [
        (index, variant)
        for index, variant in enumerate(meta.variants)
        if (variant.kind == "mp4_wm") == args.wm
    ]
    return sorted(indexed, key=lambda item: (-int(item[1].kind == "mp4_hd"), item[0]))


@dataclass
class Candidate:
    meta: MediaMeta
    variant: Variant
    measured: VideoQuality
    rank: tuple
    path: Path
    transfer: dict
    profile: dict | None = None
    frame: dict | None = None


def compare_videos(db, url, metas, cfg, args, folder, probe_binary, checked, failures):
    if args.dry_run:
        plans = []
        chosen = None
        seen = set()
        for meta in metas:
            for _, variant in allowed_variants(meta, args):
                if variant.url in seen:
                    continue
                seen.add(variant.url)
                if chosen is None:
                    chosen = (meta, variant)
                plans.append(
                    dict(
                        provider=meta.provider,
                        variant=variant.kind,
                        width_hint=variant.width_hint,
                        height_hint=variant.height_hint,
                        bitrate_bps_hint=variant.bitrate_bps_hint,
                    )
                )
        if chosen is None:
            raise Error("E_PROVIDER", "Tidak ada kandidat video sesuai filter.")
        meta, variant = chosen
        result = result_for(url, meta, args, variant.kind)
        result.update(quality_fields(args, "pending"))
        result.update(
            providers_checked=list(checked),
            candidates=plans,
            path=str(destination(folder, stem(meta, cfg.name_pattern), "mp4", args.save_meta)),
        )
        if args.quality == "source":
            result.update(fidelity.pending(args))
            if failures:
                result["warnings"].append("FIDELITY_PARTIAL")
            return result
        if failures:
            warning = "BEST_PARTIAL" if args.quality == "best" else "HD_PARTIAL"
            result["warnings"].append(f"{warning}: Sebagian provider tidak dapat direncanakan.")
        return result

    folder.mkdir(parents=True, exist_ok=True)
    seen = set()
    search = fidelity.Search(args.reference_profile) if args.quality == "source" else None
    checked_count = verified = 0
    winner = None
    frame_cache = {}
    with tempfile.TemporaryDirectory(dir=folder, prefix=".tkdl-") as tmp:
        staging = Path(tmp)
        for priority, meta in enumerate(metas):
            variants = allowed_variants(meta, args)
            if not variants:
                failures.append(
                    (meta.provider, Error("E_PROVIDER", "Varian sesuai filter tidak tersedia."))
                )
            refreshed = False
            for index, original in variants:
                variant = (
                    original
                    if not refreshed
                    else next((v for v in meta.variants if v.kind == original.kind), None)
                )
                if variant is None:
                    failures.append(
                        (
                            meta.provider,
                            Error("E_PROVIDER", "Varian tidak tersedia setelah penyegaran."),
                        )
                    )
                    continue
                if variant.url in seen:
                    continue
                seen.add(variant.url)
                checked_count += 1
                part = staging / f"candidate-{checked_count}.part"
                try:
                    try:
                        stats = video_transfer(
                            variant.url, part, cfg, args, meta, variant.kind, folder
                        )
                    except Error as e:
                        if e.code != "E_EXPIRED":
                            raise
                        if refreshed:
                            invalidate(db, meta, args)
                            raise
                        refreshed = True
                        meta = refresh(db, url, meta, cfg, args)
                        variant = next((v for v in meta.variants if v.kind == original.kind), None)
                        if variant is None:
                            raise Error("E_PROVIDER", "Varian hilang setelah penyegaran.")
                        if variant.url in seen:
                            checked_count -= 1
                            part.unlink(missing_ok=True)
                            continue
                        seen.add(variant.url)
                        try:
                            stats = video_transfer(
                                variant.url, part, cfg, args, meta, variant.kind, folder
                            )
                        except Error as retry:
                            if retry.code == "E_EXPIRED":
                                invalidate(db, meta, args)
                            raise
                    profile = frame = None
                    if search:
                        best, selected = search.best, search.selected
                        previous_profile = getattr(search, "profile", None)
                        measured, better = search.evaluate(probe_binary, part, cfg, meta, variant)
                        profile = search.current_profile
                        rank = ()
                    else:
                        measured = quality.probe(probe_binary, part, cfg.probe_timeout)
                        rank = quality.score(measured, priority, index)
                        if args.quality == "hd":
                            rank = (min(measured.width, measured.height) >= 720, *rank)
                        better = winner is None or rank > winner.rank
                    if better and getattr(args, "audit", False):
                        try:
                            profile = profile or inspection.inspect(probe_binary, part, cfg)
                            digest = file_info(part)["sha256"]
                            if digest not in frame_cache:
                                frame_cache[digest] = audit.deep(
                                    args.audit_binary, part, profile, cfg
                                )
                            frame = frame_cache[digest]
                        except Error:
                            if search:
                                search.rows.pop()
                                search.scores.pop()
                                search.best, search.selected, search.profile = (
                                    best,
                                    selected,
                                    previous_profile,
                                )
                            raise
                except Error as e:
                    if e.code == "E_FFMPEG":
                        raise
                    e.variant = variant.kind
                    failures.append((meta.provider, e))
                    part.unlink(missing_ok=True)
                    continue
                verified += 1
                if better:
                    if winner:
                        winner.path.unlink()
                    winner = Candidate(meta, variant, measured, rank, part, stats, profile, frame)
                else:
                    part.unlink()
            if (
                args.quality == "hd"
                and winner
                and min(winner.measured.width, winner.measured.height) >= 720
            ):
                break
        if winner is None:
            if search and args.require_original:
                raise Error("E_ORIGINAL_UNAVAILABLE", "Tidak ada kandidat yang cocok.")
            if not search and checked_count == 0 and failures:
                raise unavailable(failures)
            raise Error(
                "E_QUALITY", "Tidak ada kandidat MP4 yang dapat ditransfer dan diverifikasi."
            )
        result = result_for(url, winner.meta, args, winner.variant.kind)
        result.update(
            quality_fields(
                args,
                "partial" if failures else "verified",
                winner.measured,
                checked_count,
                verified,
            )
        )
        result["providers_checked"] = list(checked)
        if args.quality == "hd" and min(winner.measured.width, winner.measured.height) < 720:
            result["warnings"].append(
                "HD_UNAVAILABLE: Semua kandidat terverifikasi berada di bawah HD."
            )
        if search:
            search.report(result, failures, args)
        elif failures and args.quality == "best":
            result["warnings"].append(
                "BEST_PARTIAL: Sebagian kandidat atau provider tidak dapat diperiksa."
            )
        elif failures:
            result["warnings"].append(
                "HD_PARTIAL: Sebagian kandidat atau provider tidak dapat diperiksa."
            )
        audit.fields(result, winner.profile, winner.frame)
        add_transfer(result, winner.transfer)
        args.verified_candidate = True
        return publish_file(
            db,
            winner.meta,
            winner.path,
            folder,
            stem(winner.meta, cfg.name_pattern),
            cfg,
            args,
            result,
        )


def single_operation(db, url, metas, cfg, args, folder, binary, probe_binary, checked, failures):
    for meta in metas:
        if args.format != "photo":
            try:
                pick_source(meta, args)
            except Error as e:
                failures.append((meta.provider, e))
                continue
        for attempt in range(2):
            try:
                if args.format == "photo":
                    return save_album(db, url, meta, cfg, args, folder, checked)
                return save_single(db, url, meta, cfg, args, folder, binary, probe_binary, checked)
            except Error as e:
                if (
                    hasattr(e, "path")
                    or e.code == "E_FFMPEG"
                    or isinstance(e, duplicates.LockError)
                ):
                    raise
                if e.code == "E_EXPIRED":
                    invalidate(db, meta, args)
                    if not attempt:
                        try:
                            meta = refresh(db, url, meta, cfg, args)
                        except Error as refresh_error:
                            if args.photo_selection is not None:
                                raise
                            e = refresh_error
                        else:
                            continue
                if args.photo_selection is not None:
                    raise
                if args.format == "mp4" and getattr(args, "audit", False) and e.code == "E_QUALITY":
                    failures.append((meta.provider, e))
                    break
                if args.format not in ("photo", "mp3"):
                    raise
                failures.append((meta.provider, e))
                break
    raise unavailable(failures)


def run(args, cfg):
    args = copy(args)
    args.photo_selection = photos.parse_selection(args.photo_selection, cfg.max_photos)
    validate_options(args)
    url, media_id, _hint = resolve(args.url, cfg.timeout_read)
    snapshot = getattr(args, "gallery_snapshot", None)
    if snapshot is not None:
        snapshot.validate(url, media_id, args.provider)
        if args.photo_selection is None or args.format not in ("auto", "photo"):
            raise Error("E_INPUT", "Pilih foto dari galeri sebelum mengunduh.")
        if args.provider == "auto" and snapshot.provider not in cfg.providers_enabled:
            raise gallery.stale("Provider galeri tidak aktif. Perbarui pratinjau.")
    binary = (
        ffmpeg.locate(cfg.ffmpeg_path)
        if (args.format == "mp3" and not args.dry_run and args.duplicate != "reuse")
        else None
    )
    folder = Path(history.output_root(cfg.output_dir))
    checked, failures = [], []
    incomplete = photos.incomplete_folders(folder)
    with closing(cache.connect(args.dry_run)) as db:
        if snapshot is None:
            metas = metadata_stream(db, url, media_id, cfg, args, checked, failures)
            first = next(metas, None)
        else:
            checked.append(snapshot.provider)
            metas = iter(())
            first = snapshot.meta
        if first is None:
            raise unavailable(failures)
        validate_options(args, first.media_type)
        if getattr(args, "audit", False) and not args.dry_run:
            args.audit_binary = ffmpeg.locate(cfg.ffmpeg_path)
            if not quality.locate(cfg):
                raise Error("E_FFMPEG", "Audit memerlukan ffprobe.")
        probe_binary = (
            quality.locate(cfg) if args.quality == "source" and not args.dry_run else None
        )
        if args.quality == "source":
            if not probe_binary and not args.dry_run:
                raise Error("E_FFMPEG", "Source memerlukan ffprobe. Atur TKDL_FFPROBE_PATH.")
            args.reference_profile = fidelity.reference(args, cfg, probe_binary)
        if getattr(args, "compare", False):
            from .comparison import build

            return build(
                db, url, chain((first,), metas), cfg, args, folder, probe_binary, checked, failures
            )
        if args.photo_selection is not None:
            metas = iter(())
        if args.format != "photo" and args.duplicate == "reuse" and not args.dry_run:
            with duplicates.publication_lock(media_id, folder):
                existing = duplicates.find(db, first, cfg, args)
                if existing:
                    result = duplicates.reused_result(existing, args, "previous_verified", url)
                    if args.format == "mp4":
                        enabled = (
                            cfg.resume_enabled
                            if getattr(args, "resume", None) is None
                            else args.resume
                        )
                        result.update(
                            selection_mode="automatic",
                            selected_candidate_id=None,
                            recommended_candidate_id=None,
                            transfer=resume.summary(enabled),
                        )
                        result.setdefault("frame_integrity", {"status": "not_run"})
                        result.setdefault("av_sync", {"status": "not_run"})
                    result["warnings"].extend(
                        f"INCOMPLETE_ALBUM: Album terputus tersimpan di {path}."
                        for path in incomplete
                    )
                    return result
        if args.format == "mp3" and not args.dry_run and binary is None:
            binary = ffmpeg.locate(cfg.ffmpeg_path)
        if args.format == "mp4" and args.quality != "source" and not args.dry_run:
            probe_binary = quality.locate(cfg)
        metas = chain((first,), metas)
        if (
            args.format == "mp4"
            and args.quality == "best"
            and not probe_binary
            and not args.dry_run
        ):
            raise Error(
                "E_FFMPEG",
                "Mode Best memerlukan ffprobe. Pasang FFmpeg dengan ffprobe atau atur TKDL_FFPROBE_PATH.",
            )
        if args.format == "mp4" and args.quality != "standard" and (probe_binary or args.dry_run):
            result = compare_videos(
                db, url, metas, cfg, args, folder, probe_binary, checked, failures
            )
        else:
            result = single_operation(
                db, url, metas, cfg, args, folder, binary, probe_binary, checked, failures
            )
        result.setdefault("providers_checked", list(checked))
        if args.dry_run:
            if args.format == "mp4":
                result.update(
                    audit_requested=getattr(args, "audit", False),
                    resume_enabled=cfg.resume_enabled
                    if getattr(args, "resume", None) is None
                    else args.resume,
                    frame_integrity={"status": "not_run"},
                    av_sync={"status": "not_run"},
                )
            result["previous_downloads_count"] = db.execute(
                "SELECT count(*) FROM history_entries WHERE media_id=?", (media_id,)
            ).fetchone()[0]
        result["warnings"].extend(
            f"INCOMPLETE_ALBUM: Album terputus tersimpan di {path}." for path in incomplete
        )
        return result
