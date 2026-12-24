import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from datetime import datetime, timezone
from pathlib import Path

from . import cache
from .models import Error

FORMATS = ("mp4", "mp3", "photo", "unknown")
PAGE_SIZE = 20
PAGE_MAX = 100
SEARCH_MAX = 200
MAX_ID = 2**63 - 1
# Only public download result fields belong in the persistent snapshot.
RESULT_FIELDS = {
    "frame_integrity",
    "av_sync",
    "timeline",
    "selection_mode",
    "selected_candidate_id",
    "recommended_candidate_id",
    "aliases",
    "transfer",
    "fidelity",
    "integrity_status",
    "original_status",
    "fidelity_scan_status",
    "canonical_url",
    "video_id",
    "provider",
    "title",
    "author",
    "duration_s",
    "media_type",
    "variant",
    "format",
    "dry_run",
    "warnings",
    "quality_requested",
    "quality_status",
    "quality",
    "candidates_checked",
    "candidates_verified",
    "provider_scope",
    "providers_checked",
    "photo_output",
    "photo_count",
    "photo_total",
    "selected_photos",
    "audio_included",
    "files",
    "path",
    "bytes",
    "sha256",
    "download_status",
    "duplicate_policy",
    "duplicate_reason",
}


def file_info(path):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"name": path.name, "bytes": path.stat().st_size, "sha256": digest}


def output_root(path):
    return str(Path(path).expanduser().resolve())


def normalized(path):
    return os.path.normcase(os.path.abspath(path))


def request_options(args, cfg):
    return {
        "format": args.format,
        "quality": args.quality,
        **(
            dict(
                fidelity_policy_version=1,
                reference_sha256=getattr(args, "reference_sha256", None),
                require_original=args.require_original,
            )
            if args.quality == "source"
            else {}
        ),
        "watermark": args.wm,
        "provider_requested": args.provider,
        "providers_enabled": list(cfg.providers_enabled),
        "photo_output": args.photo_output,
        "selected_photos": getattr(args, "selected_photos", None)
        if args.format == "photo"
        else None,
        "with_audio": args.with_audio,
        "name_pattern": cfg.name_pattern,
        "save_meta": args.save_meta,
    }


def record_result(db, result, args, cfg, members, content_digest):
    path = Path(result["path"])
    folder_album = result["format"] == "photo" and result["photo_output"] == "folder"
    if folder_album:
        old_files = [
            (path / f["name"], f["sha256"], f["bytes"]) for f in members if f["role"] != "metadata"
        ]
    else:
        old_files = [(path, result["sha256"], result["bytes"])]
    snapshot = {key: value for key, value in result.items() if key in RESULT_FIELDS}
    entry = {
        "media_id": result["video_id"],
        "canonical_url": result["canonical_url"],
        "title": result["title"],
        "author": result["author"],
        "media_type": result["media_type"],
        "output_format": result["format"],
        "provider": result["provider"],
        "variant": result["variant"],
        "output_path": str(path),
        "output_root": output_root(path.parent),
        "bytes": result["bytes"],
        "sha256": result["sha256"],
        "content_sha256": content_digest,
        "created_at": int(time.time()),
        "options_json": json.dumps(request_options(args, cfg), ensure_ascii=False),
        "result_json": json.dumps(snapshot, ensure_ascii=False),
    }
    return cache.record_many(db, result["video_id"], old_files, entry=entry, members=members)


def basename(value):
    return value.replace("\\", "/").rsplit("/", 1)[-1] if value else ""


def json_object(value):
    try:
        data = json.loads(value)
        return data if isinstance(data, dict) else None
    except (TypeError, ValueError):
        return None


def select_rows(db, sql, params=()):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(sql, params).fetchall()


def get_members(db, entry_id):
    return [
        {
            "ordinal": row["ordinal"],
            "role": row["role"],
            "name": row["relative_name"],
            "bytes": row["bytes"],
            "sha256": row["sha256"],
        }
        for row in select_rows(
            db, "SELECT * FROM history_files WHERE entry_id=? ORDER BY ordinal", (entry_id,)
        )
    ]


def record_from_row(db, row):
    entry = dict(row)
    entry["history_id"] = entry["id"]
    entry["legacy"] = bool(entry["legacy"])
    entry["options"] = json_object(entry.pop("options_json"))
    entry["result"] = json_object(entry.pop("result_json"))
    if entry["output_format"] == "mp4" and entry["result"]:
        entry["result"].setdefault("frame_integrity", {"status": "not_run"})
        entry["result"].setdefault("av_sync", {"status": "not_run"})
        entry["result"].setdefault("selection_mode", "unknown")
    entry["created_at"] = datetime.fromtimestamp(entry["created_at"], timezone.utc).isoformat()
    entry["files"] = get_members(db, entry["id"])
    entry["photo_output"] = (entry["options"] or {}).get("photo_output")
    if (
        entry["legacy"]
        and entry["output_format"] == "photo"
        and Path(entry["output_path"]).suffix.lower() == ".zip"
    ):
        entry["photo_output"] = "zip"
    restore_photo_selection(entry)
    entry["file_status"] = file_status(entry)
    return entry


def photo_manifest_matches(entry, selected, *, inferred=False):
    result, options = entry["result"], entry["options"]
    saved = result.get("files")
    if not isinstance(saved, list):
        return False
    actual = [item for item in entry["files"] if item["role"] in ("photo", "audio")]
    fields = ("name", "role", "bytes", "sha256")
    if len(actual) != len(saved) or any(
        not isinstance(record, dict)
        or any(record.get(key) != item[key] for key in fields)
        or not item["sha256"]
        or type(item["bytes"]) is not int
        for item, record in zip(actual, saved)
    ):
        return False
    media = [item for item in actual if item["role"] == "photo"]
    sound = [item for item in actual if item["role"] == "audio"]
    count = len(selected)
    if (
        len(media) != count
        or actual[:count] != media
        or len(sound) != int(bool(result.get("audio_included")))
        or bool(result.get("audio_included")) != bool(options.get("with_audio"))
        or (sound and sound[0]["name"] != "audio.mp3")
    ):
        return False
    if entry["photo_output"] == "file":
        if inferred or count != 1 or sound or media[0]["name"] != Path(entry["output_path"]).name:
            return False
    elif entry["photo_output"] in ("folder", "zip"):
        if any(
            not re.fullmatch(rf"{index:03d}\.(jpg|png|webp)", item["name"])
            for index, item in zip(selected, media)
        ):
            return False
    else:
        return False
    if not inferred and any(record.get("index") != index for record, index in zip(saved, selected)):
        return False
    return True


def restore_photo_selection(entry):
    if entry["output_format"] != "photo":
        return
    result, options = entry["result"] or {}, entry["options"] or {}
    entry["photo_total"] = result.get("photo_total")
    entry["photo_count"] = result.get("photo_count")
    entry["audio_included"] = result.get("audio_included")
    entry["selected_photos"] = None
    entry["selection_inferred"] = False
    if entry["legacy"] or not result or not options:
        return
    selected = options.get("selected_photos")
    if selected is not None:
        total = result.get("photo_total")
        if (
            isinstance(selected, list)
            and selected
            and type(total) is int
            and total > 0
            and all(type(i) is int and 1 <= i <= total for i in selected)
            and selected == sorted(set(selected)) == result.get("selected_photos")
            and len(selected) == result.get("photo_count")
            and photo_manifest_matches(entry, selected)
        ):
            entry["selected_photos"] = selected
        return
    # Basalt 1.2 wrote complete albums, but only a complete, ordered manifest proves that.
    count = result.get("photo_count")
    if (
        "photo_total" in result
        or "selected_photos" in result
        or entry["photo_output"] not in ("folder", "zip")
        or type(count) is not int
        or count <= 0
        or count > len(entry["files"])
    ):
        return
    selected = list(range(1, count + 1))
    if not photo_manifest_matches(entry, selected, inferred=True):
        return
    options["selected_photos"] = selected
    for index, item in zip(selected, result["files"]):
        item["index"] = index
        item["extension"] = Path(item["name"]).suffix.lstrip(".")
    result.update(photo_total=count, selected_photos=selected)
    entry.update(photo_total=count, selected_photos=selected, selection_inferred=True)


def validate_list(search=None, output_format=None, limit=None, offset=None):
    if search is not None and (not isinstance(search, str) or len(search.strip()) > SEARCH_MAX):
        raise Error("E_INPUT", "Pencarian history maksimal 200 karakter.")
    if output_format is not None and output_format not in FORMATS:
        raise Error("E_INPUT", "Format history tidak valid.")
    limit = PAGE_SIZE if limit is None else limit
    offset = 0 if offset is None else offset
    if type(limit) is not int or not 1 <= limit <= PAGE_MAX:
        raise Error("E_INPUT", "Limit history harus antara 1 dan 100.")
    if type(offset) is not int or not 0 <= offset <= MAX_ID:
        raise Error("E_INPUT", "Offset history tidak valid.")
    return (search or "").strip(), output_format, limit, offset


def validate_detail(entry_id):
    if type(entry_id) is not int or not 1 <= entry_id <= MAX_ID:
        raise Error("E_INPUT", "ID history harus bilangan bulat positif.")


def list_entries(db, search=None, output_format=None, limit=None, offset=None):
    search, output_format, limit, offset = validate_list(search, output_format, limit, offset)
    db.create_function("casefold", 1, lambda value: str(value or "").casefold(), deterministic=True)
    db.create_function("basename", 1, basename, deterministic=True)
    where = []
    params = []
    if search:
        # instr performs a literal substring search, including % and _.
        where.append(
            "("
            + " OR ".join(
                f"instr(casefold({field}), ?) > 0"
                for field in ("title", "author", "media_id", "basename(output_path)")
            )
            + ")"
        )
        params.extend([search.casefold()] * 4)
    if output_format:
        where.append("output_format=?")
        params.append(output_format)
    clause = " WHERE " + " AND ".join(where) if where else ""
    total = db.execute("SELECT count(*) FROM history_entries" + clause, params).fetchone()[0]
    rows = select_rows(
        db,
        "SELECT * FROM history_entries"
        + clause
        + " ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    )
    return {
        "operation": "history",
        "entries": [record_from_row(db, row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def candidates(db, media_id, output_format=None, limit=None):
    sql = "SELECT * FROM history_entries WHERE media_id=?"
    params = [media_id]
    if output_format is not None:
        sql += " AND output_format=?"
        params.append(output_format)
    sql += " ORDER BY created_at DESC,id DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    for row in select_rows(db, sql, params):
        yield record_from_row(db, row)


def detail(db, entry_id, verify=False):
    validate_detail(entry_id)
    rows = select_rows(db, "SELECT * FROM history_entries WHERE id=?", (entry_id,))
    if not rows:
        raise Error("E_HISTORY_NOT_FOUND", "Entri riwayat tidak ditemukan.")
    entry = record_from_row(db, rows[0])
    result = {"operation": "history_detail", "entry": entry}
    if verify:
        result["verification"] = verify_entry(entry)
        snapshot = entry.get("result") or {}
        if snapshot.get("fidelity"):
            if result["verification"]["status"] != "verified":
                snapshot["integrity_status"] = "failed"
            if snapshot.get("original_status") == "original_matched" and (
                snapshot["integrity_status"] != "source_verified"
                or entry["sha256"] != entry["options"].get("reference_sha256")
            ):
                snapshot["original_status"] = "not_checked"
        if result["verification"]["status"] not in ("verified", "present"):
            entry["file_status"] = result["verification"]["status"]
    return result


def reparse(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def checked_stat(path, root, directory=False):
    """Inspect only recorded paths within the original output root."""
    try:
        if not path.is_absolute() or not root.is_absolute():
            return "unverified", None
        if normalized(root.resolve()) != normalized(root):
            return "changed", None
        relative = path.relative_to(root)
        if not relative.parts:
            return "changed", None
        current = root
        info = current.lstat()
        if reparse(info) or not stat.S_ISDIR(info.st_mode):
            return "changed", None
        for part in relative.parts:
            if part in (".", ".."):
                return "changed", None
            current = current / part
            info = current.lstat()
            if reparse(info):
                return "changed", None
            if current != path and not stat.S_ISDIR(info.st_mode):
                return "changed", None
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        return ("present", info) if expected(info.st_mode) else ("changed", None)
    except FileNotFoundError:
        return "missing", None
    except ValueError:
        return "changed", None
    except (OSError, RuntimeError):
        return "inaccessible", None


def size_status(path, root, expected_size):
    status, info = checked_stat(path, root)
    if status != "present":
        return status
    if expected_size is None:
        return "unverified"
    return "present" if info.st_size == expected_size else "changed"


def local_members(entry):
    path = Path(entry["output_path"])
    if entry["photo_output"] == "folder":
        members = []
        for item in entry["files"]:
            name = item["name"]
            if not name or basename(name) != name or name in (".", ".."):
                return None
            members.append((path / name, item))
        return members
    # An archive hash verifies its internal manifest and metadata without extracting it.
    if entry["photo_output"] == "zip" and not entry["legacy"]:
        members = [(path, item) for item in entry["files"] if item["role"] == "archive"]
        return members if len(members) == 1 else None
    members = []
    for item in entry["files"]:
        if item["role"] == "metadata":
            sidecar = path.with_suffix(".json")
            if item["name"] != sidecar.name:
                return None
            members.append((sidecar, item))
        elif item["name"] == path.name:
            members.append((path, item))
        else:
            return None
    return members if any(p == path for p, _ in members) else None


def file_status(entry):
    path = Path(entry["output_path"])
    root = Path(entry["output_root"] or path.parent)
    folder = entry["photo_output"] == "folder"
    status, _ = checked_stat(path, root, directory=folder)
    if status != "present":
        return status
    if folder:
        try:
            (path / ".sift-incomplete").lstat()
            return "incomplete"
        except FileNotFoundError:
            pass
        except OSError:
            return "inaccessible"
    members = local_members(entry)
    if not members:
        return "unverified"
    statuses = [size_status(member, root, item["bytes"]) for member, item in members]
    for status in ("missing", "changed", "inaccessible", "unverified"):
        if status in statuses:
            return status
    if folder:
        try:
            if {member.name for member, _ in members} != {member.name for member in path.iterdir()}:
                return "changed"
        except OSError:
            return "inaccessible"
    if any(not item["sha256"] for _, item in members):
        return "unverified"
    return "present"


def checked_hash(path, root, item):
    status, before = checked_stat(path, root)
    if status != "present":
        return status
    if item["bytes"] is None or not item["sha256"]:
        return "unverified"
    if before.st_size != item["bytes"]:
        return "changed"
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or (
                opened.st_dev,
                opened.st_ino,
                opened.st_size,
            ) != (before.st_dev, before.st_ino, before.st_size):
                return "changed"
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        status, after = checked_stat(path, root)
        if status != "present":
            return status
        if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        ) or digest != item["sha256"]:
            return "changed"
        return "verified"
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "inaccessible"


def verify_entry(entry):
    status = file_status(entry)
    members = local_members(entry)
    if status == "incomplete" or not members:
        return {"status": status, "files": []}
    path = Path(entry["output_path"])
    root = Path(entry["output_root"] or path.parent)
    results = [
        {
            "name": item["name"],
            "role": item["role"],
            "sha256": item["sha256"],
            "status": checked_hash(member, root, item),
        }
        for member, item in members
    ]
    if status == "present":
        status = next(
            (
                state
                for state in ("missing", "changed", "inaccessible", "unverified")
                if any(item["status"] == state for item in results)
            ),
            "verified",
        )
    return {"status": status, "files": results}
