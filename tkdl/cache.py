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


def connect(dry=False):
    path = Path.home() / ".cache/tkdl/sift.sqlite3"
    if not dry:
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(":memory:" if dry else path, timeout=10)
    if dry and path.is_file():
        source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            source.backup(db)
        finally:
            source.close()
    db.executescript(SCHEMA)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            db.execute("INSERT OR IGNORE INTO media_cache SELECT * FROM videos")
            db.execute("PRAGMA user_version = 2")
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


def record(db, video_id, path, digest, size):
    record_many(db, video_id, [(path, digest, size)])


def record_many(db, video_id, files):
    with db:
        db.executemany(
            "INSERT INTO downloads VALUES(?,?,?,?,unixepoch())",
            [(video_id, str(path), digest, size) for path, digest, size in files],
        )
