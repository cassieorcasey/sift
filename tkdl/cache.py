import json
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path

from .models import MediaMeta, Variant

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos(video_id TEXT PRIMARY KEY, provider TEXT NOT NULL,
 meta_json TEXT NOT NULL, fetched_at INTEGER NOT NULL);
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
    return db


def get(db, video_id, ttl):
    row = db.execute(
        "SELECT meta_json FROM videos WHERE video_id=? AND fetched_at>?",
        (video_id, time.time() - ttl * 3600),
    ).fetchone()
    if row:
        try:
            data = json.loads(row[0])
            data["variants"] = [Variant(**v) for v in data["variants"]]
            if data["id"] == video_id:
                return MediaMeta(**data)
        except (KeyError, TypeError, ValueError):
            pass


def put(db, meta):
    with db:
        db.execute(
            "INSERT OR REPLACE INTO videos VALUES(?,?,?,unixepoch())",
            (meta.id, meta.provider, json.dumps(asdict(meta))),
        )


def discard(db, video_id):
    with db:
        db.execute("DELETE FROM videos WHERE video_id=?", (video_id,))


def record(db, video_id, path, digest, size):
    with db:
        db.execute(
            "INSERT INTO downloads VALUES(?,?,?,?,unixepoch())", (video_id, str(path), digest, size)
        )
