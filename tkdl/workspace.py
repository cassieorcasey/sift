"""Owned, bounded temporary media storage beneath the chosen output root."""

import json
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .duplicates import LockError, file_lock
from .history import reparse
from .models import Error


def safe(path, directory=False, missing=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if missing:
            return False
        raise
    if reparse(info) or not (
        stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    ):
        raise Error("E_IO", "Workspace Sift tidak aman.")
    return True


def write(path, data):
    safe(path, missing=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read(path):
    if not safe(path, missing=True):
        return None
    try:
        if path.stat().st_size > 16_000_000:
            raise ValueError
        value = json.loads(path.read_text("utf-8"))
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, UnicodeError) as e:
        raise Error("E_IO", "Manifest workspace Sift tidak valid.") from e


class Workspace:
    def __init__(self, root, create=True):
        self.root = Path(root)
        self.path = self.root / ".sift-work"
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
            safe(self.root, directory=True)
        self.exists = safe(self.path, directory=True, missing=True)
        expected = {"app": "sift", "version": 1, "root": str(self.root)}
        if not self.exists and create:
            try:
                self.path.mkdir()
                write(self.path / "marker.json", expected)
            except FileExistsError:
                pass
            self.exists = True
        if self.exists:
            marker = self.path / "marker.json"
            for _ in range(20):
                if safe(marker, missing=True):
                    break
                time.sleep(0.05)
            if read(marker) != expected:
                raise Error("E_IO", "Marker workspace Sift tidak valid.")
            for name in ("comparisons", "resume", "locks"):
                sub = self.path / name
                sub.mkdir(exist_ok=True)
                safe(sub, directory=True)

    @contextmanager
    def lock(self, name, timeout=None):
        path = self.path / "locks" / (name + ".lock")
        safe(path, missing=True)
        with file_lock(path, timeout):
            yield

    def session(self, kind, key, create=False):
        if kind not in ("comparisons", "resume"):
            raise Error("E_IO", "Jenis workspace tidak valid.")
        if (
            not key
            or any(
                c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
                for c in key
            )
            or len(key) not in (32, 64)
        ):
            raise Error("E_INPUT", "ID workspace tidak valid.")
        path = self.path / kind / key
        if create:
            path.mkdir(exist_ok=True)
        return path if safe(path, directory=True, missing=True) else None

    def entries(self, kind):
        if kind not in ("comparisons", "resume"):
            raise Error("E_IO", "Jenis workspace tidak valid.")
        for path in (self.path / kind).iterdir():
            if len(path.name) in (32, 64) and all(
                c in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
                for c in path.name
            ):
                if safe(path, directory=True, missing=True):
                    yield path

    def reap(self, cfg, *, skip=None):
        if not self.exists:
            return
        now = time.time()
        for kind, prefix, name in (
            ("comparisons", "comparison-", "manifest.json"),
            ("resume", "resume-", "checkpoint.json"),
        ):
            for directory in self.entries(kind):
                if (kind, directory.name) == skip:
                    continue
                try:
                    with self.lock(prefix + directory.name, timeout=0):
                        record = read(directory / name)
                        if not record:
                            continue
                        if kind == "comparisons":
                            if (
                                record.get("schema_version") != 1
                                or record.get("comparison_id") != directory.name
                                or record.get("output_root") != str(self.root)
                                or record.get("state") == "expired"
                                or not isinstance(record.get("expires_at"), (int, float))
                                or record["expires_at"] > now
                            ):
                                continue
                            remove(
                                directory,
                                [
                                    p.name
                                    for p in directory.iterdir()
                                    if re.fullmatch(r"candidate-\d{2}\.mp4\.part", p.name)
                                    or p.name == "meta.part"
                                ],
                            )
                            record.update(state="expired", candidates=[], receipt=None, reserved=0)
                            write(directory / name, record)
                        elif (
                            record.get("identity", {}).get("root") == str(self.root)
                            and isinstance(record.get("updated"), (float, int))
                            and now - record["updated"] >= cfg.resume_ttl_seconds
                        ):
                            remove(directory, ("checkpoint.json", "media.part"))
                except LockError:
                    continue


def remove(path, names):
    for name in names:
        file = path / name
        if safe(file, missing=True):
            file.unlink()
