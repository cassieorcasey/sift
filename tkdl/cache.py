import json
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path

from .models import MediaMeta, Photo, Variant

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos(video_id TEXT PRIMARY KEY, provider TEXT NOT NULL,
 meta_json TEXT NOT NULL, fetched_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS media_cache(media_id TEXT NOT NULL, provider TEXT NOT NULL,
 meta_json TEXT NOT NULL, fetched_at INTEGER NOT NULL, PRIMARY KEY(media_id, provider));
CREATE TABLE IF NOT EXISTS downloads(video_id TEXT NOT NULL,path TEXT NOT NULL,
 sha256 TEXT,bytes INTEGER,at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS breaker(provider TEXT PRIMARY KEY,fails INTEGER NOT NULL DEFAULT 0,
 opened_at INTEGER);
CREATE TABLE IF NOT EXISTS rate_limits(provider TEXT PRIMARY KEY, next_at REAL NOT NULL);
"""

HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS history_entries (
 id INTEGER PRIMARY KEY, media_id TEXT NOT NULL, canonical_url TEXT, title TEXT, author TEXT,
 media_type TEXT NOT NULL CHECK(media_type IN ('video','photo','unknown')),
 output_format TEXT NOT NULL CHECK(output_format IN ('mp4','mp3','photo','unknown')),
 provider TEXT, variant TEXT, output_path TEXT NOT NULL, output_root TEXT,
 bytes INTEGER, sha256 TEXT, content_sha256 TEXT, created_at INTEGER NOT NULL,
 options_json TEXT, result_json TEXT, legacy INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS history_files (
 entry_id INTEGER NOT NULL REFERENCES history_entries(id) ON DELETE CASCADE,
 ordinal INTEGER NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('video','audio','photo','archive','metadata','legacy')),
 relative_name TEXT NOT NULL, bytes INTEGER, sha256 TEXT,
 PRIMARY KEY(entry_id, ordinal)
);
CREATE INDEX IF NOT EXISTS history_media
 ON history_entries(media_id, output_format, created_at DESC);
CREATE INDEX IF NOT EXISTS history_recent ON history_entries(created_at DESC, id DESC);
"""


def database_dir():
    return Path.home() / ".cache/tkdl"


def migrate_history(db):
    # executescript implicitly commits, so execute the DDL individually inside the migration.
    for statement in HISTORY_SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)
    for media_id, old_path, digest, size, timestamp in db.execute(
        "SELECT video_id,path,sha256,bytes,at FROM downloads ORDER BY rowid"
    ):
        path = Path(old_path)
        ext = path.suffix.lower()
        output_format = {
            ".mp4": "mp4",
            ".mp3": "mp3",
            ".zip": "photo",
            ".jpg": "photo",
            ".jpeg": "photo",
            ".png": "photo",
            ".webp": "photo",
        }.get(ext, "unknown")
        media_type = {"mp4": "video", "photo": "photo"}.get(output_format, "unknown")
        cursor = db.execute(
            """INSERT INTO history_entries
            (media_id,media_type,output_format,output_path,output_root,bytes,sha256,
             content_sha256,created_at,legacy) VALUES(?,?,?,?,?,?,?,?,?,1)""",
            (
                media_id,
                media_type,
                output_format,
                old_path,
                str(path.parent),
                size,
                digest,
                digest if output_format in ("mp4", "mp3") else None,
                timestamp,
            ),
        )
        db.execute(
            "INSERT INTO history_files VALUES(?,0,'legacy',?,?,?)",
            (cursor.lastrowid, path.name, size, digest),
        )


def connect(dry=False):
    path = database_dir() / "sift.sqlite3"
    if not dry:
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(":memory:" if dry else path, timeout=10)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        if dry and path.is_file():
            source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            try:
                source.backup(db)
            finally:
                source.close()
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            db.executescript(SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("PRAGMA user_version").fetchone()[0] < 2:
                    db.execute("INSERT OR IGNORE INTO media_cache SELECT * FROM videos")
                    db.execute("PRAGMA user_version = 2")
                if db.execute("PRAGMA user_version").fetchone()[0] < 3:
                    migrate_history(db)
                    db.execute("PRAGMA user_version = 3")
    except BaseException:
        db.close()
        raise
    return db


def get(db, video_id, ttl, provider=None):
    row = db.execute(
        """SELECT meta_json, provider FROM media_cache
        WHERE media_id=? AND fetched_at>? AND (? IS NULL OR provider=?)
        ORDER BY fetched_at DESC, provider LIMIT 1""",
        (video_id, time.time() - ttl * 3600, provider, provider),
    ).fetchone()
    if row:
        try:
            data = json.loads(row[0])
            data["variants"] = [Variant(**v) for v in data["variants"]]
            data["photos"] = [Photo(**p) for p in data.get("photos", [])]
            if data["id"] == video_id and data["provider"] == row[1]:
                return MediaMeta(**data)
        except (KeyError, TypeError, ValueError):
            pass


def put(db, meta):
    with db:
        db.execute(
            "INSERT OR REPLACE INTO media_cache VALUES(?,?,?,unixepoch())",
            (meta.id, meta.provider, json.dumps(asdict(meta))),
        )


def discard(db, video_id, provider=None):
    with db:
        db.execute(
            "DELETE FROM media_cache WHERE media_id=? AND (? IS NULL OR provider=?)",
            (video_id, provider, provider),
        )


def record(db, video_id, path, digest, size, *, entry=None, members=()):
    return record_many(db, video_id, [(path, digest, size)], entry=entry, members=members)


def record_many(db, video_id, files, *, entry=None, members=()):
    with db:
        timestamp = int(time.time()) if entry is None else entry["created_at"]
        db.executemany(
            "INSERT INTO downloads VALUES(?,?,?,?,?)",
            [(video_id, str(path), digest, size, timestamp) for path, digest, size in files],
        )
        if entry is not None:
            cursor = db.execute(
                """INSERT INTO history_entries
                (media_id,canonical_url,title,author,media_type,output_format,provider,variant,
                 output_path,output_root,bytes,sha256,content_sha256,created_at,options_json,result_json)
                VALUES(:media_id,:canonical_url,:title,:author,:media_type,:output_format,:provider,
                 :variant,:output_path,:output_root,:bytes,:sha256,:content_sha256,:created_at,
                 :options_json,:result_json)""",
                entry,
            )
            entry_id = cursor.lastrowid
            db.executemany(
                "INSERT INTO history_files VALUES(?,?,?,?,?,?)",
                [
                    (entry_id, index, item["role"], item["name"], item["bytes"], item["sha256"])
                    for index, item in enumerate(members)
                ],
            )
            return entry_id
