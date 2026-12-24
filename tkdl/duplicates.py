import errno
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from . import cache, history
from .models import Error
from .naming import stem

LOCK_TIMEOUT = 60
POLICIES = ("auto", "reuse", "keep")


class LockError(Error):
    pass


def album_fingerprint(files):
    members = [{key: file[key] for key in ("name", "role", "bytes", "sha256")} for file in files]
    payload = json.dumps(members, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def same_name(path, base, extension):
    suffix = f".{extension}" if extension else ""
    pattern = re.escape(base) + r"(?:-[1-9][0-9]*)?" + re.escape(suffix)
    return (
        re.fullmatch(pattern, Path(path).name, re.IGNORECASE if os.name == "nt" else 0) is not None
    )


def matches_request(entry, meta, cfg, args, *, legacy=False):
    if entry["output_format"] != args.format or not entry["output_root"]:
        return False
    if history.normalized(entry["output_root"]) != history.normalized(
        history.output_root(cfg.output_dir)
    ):
        return False
    ext = args.format
    if args.format == "photo":
        ext = "zip" if args.photo_output == "zip" else ""
        if args.photo_output == "file":
            ext = Path(entry["output_path"]).suffix.lower().lstrip(".")
            if ext not in ("jpg", "png", "webp"):
                return False
    if (
        getattr(args, "audit", False)
        and not (
            (entry.get("result") or {}).get("frame_integrity", {}).get("method")
            == "decoded-framehash-v1"
            and (entry.get("result") or {}).get("frame_integrity", {}).get("status") == "complete"
        )
        and not getattr(args, "verified_candidate", False)
    ):
        return False
    if args.quality == "source":
        snapshot = entry.get("result") or {}
        proof = snapshot.get("fidelity") or {}
        if not (
            snapshot.get("integrity_status") == "source_verified"
            and proof.get("source_sha256") == proof.get("output_sha256") == entry["sha256"]
        ):
            return False
        if args.require_original and entry["sha256"] != getattr(args, "reference_sha256", None):
            return False
    if entry["legacy"]:
        return (
            legacy
            and args.format in ("mp4", "mp3")
            and args.provider == "auto"
            and not args.save_meta
            and same_name(entry["output_path"], stem(meta, cfg.name_pattern), ext)
        )
    previous = entry["options"]
    if not previous or entry["media_type"] != meta.media_type:
        return False
    requested = history.request_options(args, cfg)
    if any(previous.get(key) != value for key, value in requested.items() if key != "save_meta"):
        return False
    if args.provider != "auto" and entry["provider"] != args.provider:
        return False
    if args.format == "photo":
        if not entry.get("selected_photos") or entry["selected_photos"] != args.selected_photos:
            return False
        if args.photo_selection is not None and entry["provider"] != meta.provider:
            return False
    if args.save_meta and (
        not previous.get("save_meta")
        or not any(item["role"] == "metadata" for item in entry["files"])
    ):
        return False
    stored_meta = SimpleNamespace(
        id=entry["media_id"], title=entry["title"] or "", author=entry["author"] or ""
    )
    base = stem(stored_meta, cfg.name_pattern)
    if args.format == "photo" and args.photo_output == "file":
        base += f"-{args.selected_photos[0]:03d}"
    return same_name(entry["output_path"], base, ext)


def find(db, meta, cfg, args, content_digest=None):
    if args.duplicate == "keep":
        return None
    for entry in history.candidates(db, meta.id, args.format):
        digest = manifest_digest(entry)
        if not digest or (content_digest is not None and digest != content_digest):
            continue
        if not matches_request(entry, meta, cfg, args, legacy=content_digest is not None):
            continue
        if entry["file_status"] != "present":
            continue
        if history.verify_entry(entry)["status"] == "verified":
            return entry
    return None


def manifest_digest(entry):
    """Require the persisted content identity to agree with its member hashes."""
    if entry["output_format"] in ("mp4", "mp3"):
        files = [item for item in entry["files"] if item["role"] in ("video", "audio", "legacy")]
        digest = files[0]["sha256"] if len(files) == 1 else None
        if digest != entry["sha256"]:
            return None
    elif entry["output_format"] == "photo" and not entry["legacy"]:
        media = [item for item in entry["files"] if item["role"] in ("photo", "audio")]
        if not media or any(not item["sha256"] for item in media):
            return None
        if entry["photo_output"] == "file":
            if (
                len(media) != 1
                or media[0]["role"] != "photo"
                or media[0]["sha256"] != entry["sha256"]
            ):
                return None
            digest = media[0]["sha256"]
        else:
            digest = album_fingerprint(media)
        if entry["photo_output"] == "zip":
            archive = [item for item in entry["files"] if item["role"] == "archive"]
            if len(archive) != 1 or archive[0]["sha256"] != entry["sha256"]:
                return None
    else:
        return None
    return digest if digest == entry["content_sha256"] else None


def reused_result(entry, args, reason, url):
    result = dict(
        entry["result"]
        or {
            "canonical_url": url,
            "video_id": entry["media_id"],
            "provider": entry["provider"],
            "title": entry["title"],
            "author": entry["author"],
            "duration_s": None,
            "media_type": entry["media_type"],
            "variant": entry["variant"],
            "format": entry["output_format"],
            "dry_run": False,
        }
    )
    result["warnings"] = list(result.get("warnings", []))
    if entry["legacy"]:
        result["warnings"].append(
            "LEGACY_REUSE: Isi file lama cocok; metadata unduhan lama tidak lengkap."
        )
    if reason == "previous_verified" and args.quality == "source":
        result["warnings"].append(
            "SOURCE_REUSED: Menggunakan hasil inspeksi tersimpan tanpa pencarian baru."
        )
    if reason == "previous_verified" and args.quality == "best":
        result["warnings"].append("BEST_REUSED: Kualitas menggunakan snapshot unduhan sebelumnya.")
    result.update(
        download_status="reused",
        duplicate_policy=args.duplicate,
        duplicate_reason=reason,
        history_id=entry["id"],
        path=entry["output_path"],
        bytes=entry["bytes"],
        sha256=entry["sha256"],
        dry_run=False,
    )
    return result


def downloaded_result(result, args):
    result.update(
        download_status="downloaded", duplicate_policy=args.duplicate, duplicate_reason=None
    )


@contextmanager
def publication_lock(media_id, folder):
    folder_key = history.normalized(history.output_root(folder))
    key = hashlib.sha256(f"{media_id}\0{folder_key}".encode("utf-8")).hexdigest()
    directory = cache.database_dir() / "locks"
    directory.mkdir(parents=True, exist_ok=True)
    with file_lock(directory / f"{key}.lock"):
        yield


@contextmanager
def file_lock(path, timeout=None):
    deadline = time.monotonic() + (LOCK_TIMEOUT if timeout is None else timeout)
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise LockError("E_IO", "Tidak dapat mengunci publikasi unduhan.") from e
                if time.monotonic() >= deadline:
                    raise LockError(
                        "E_IO", "Unduhan lain masih mempublikasikan hasil. Coba lagi nanti."
                    ) from e
                time.sleep(0.05)
        # Closing the descriptor releases the OS lock, including on exceptions.
        yield
