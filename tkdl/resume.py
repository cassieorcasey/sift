"""Resume only a byte representation proved by a strong validator."""

import hashlib
import os
import re
import time
from contextlib import ExitStack
from pathlib import Path

import requests

from . import workspace
from .duplicates import publication_lock
from .history import file_info
from .http import url_digest
from .models import Error, ProviderError


def summary(enabled):
    return dict(
        resume_enabled=enabled,
        resumed=False,
        bytes_resumed=0,
        network_bytes=0,
        range_attempts=0,
        restart_count=0,
    )


def strong_etag(value):
    return isinstance(value, str) and bool(re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]*"', value))


def length(headers):
    raw = headers.get("Content-Length")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.isdecimal() or len(raw) > 20:
        raise Error("E_IO", "Content-Length tidak valid.")
    return int(raw)


def valid_range(response, record):
    h = response.headers
    total, offset = record["total"], record["committed"]
    try:
        return (
            response.status_code == 206
            and h.get("Content-Range") == f"bytes {offset}-{total - 1}/{total}"
            and h.get("ETag") == record["etag"]
            and getattr(response, "effective_url_sha256", None) == record["effective_url_sha256"]
            and h.get("Content-Encoding", "identity").lower() == "identity"
            and length(h) in (None, total - offset)
        )
    except Error:
        return False


def clear(directory):
    if directory:
        workspace.remove(directory, ("checkpoint.json", "media.part"))


def load_record(directory, identity, cfg):
    if not directory:
        return None
    checkpoint_path = directory / "checkpoint.json"
    try:
        record = workspace.read(checkpoint_path)
    except Error:
        workspace.safe(checkpoint_path)
        clear(directory)
        return None
    part = directory / "media.part"
    if not record:
        clear(directory)
        return None
    try:
        n, total = record["committed"], record["total"]
        if (
            record["identity"] != identity
            or not 0 < n < total <= min(cfg.max_bytes, cfg.resume_quota_bytes)
            or time.time() - record["updated"] >= cfg.resume_ttl_seconds
            or not strong_etag(record["etag"])
            or not re.fullmatch(r"[0-9a-f]{64}", record["effective_url_sha256"])
            or not re.fullmatch(r"[0-9a-f]{64}", record["prefix_sha256"])
            or not workspace.safe(part, missing=True)
            or part.stat().st_nlink != 1
            or part.stat().st_size < n
        ):
            raise ValueError
        with part.open("r+b") as stream:
            stream.truncate(n)
        if file_info(part)["sha256"] != record["prefix_sha256"]:
            raise ValueError
        return record
    except (KeyError, TypeError, ValueError):
        clear(directory)
        return None


def reserve(ws, key, proposed, cfg):
    total = proposed["total"]
    with ws.lock("resume-quota"):
        used = 0
        for directory in ws.entries("resume"):
            if directory.name == key:
                continue
            try:
                with ws.lock("resume-" + directory.name, timeout=0):
                    record = workspace.read(directory / "checkpoint.json")
                    if record and time.time() - record["updated"] >= cfg.resume_ttl_seconds:
                        clear(directory)
                    elif record:
                        used += record["total"]
            except Error:
                record = workspace.read(directory / "checkpoint.json")
                if record:
                    used += record["total"]
                else:
                    used += cfg.max_bytes
        if used + total > cfg.resume_quota_bytes:
            return None
        directory = ws.session("resume", key, create=True)
        workspace.write(directory / "checkpoint.json", proposed)
        return directory


def checkpoint(path, record, stream, digest, count):
    stream.flush()
    os.fsync(stream.fileno())
    record.update(committed=count, prefix_sha256=digest.hexdigest(), updated=time.time())
    workspace.write(path / "checkpoint.json", record)


def consume(response, target, cfg, progress, stats, record=None, directory=None):
    total = record["total"] if record else length(response.headers)
    if total is not None and not 0 < total <= cfg.max_bytes:
        raise Error("E_IO", "Ukuran media di luar max_bytes.")
    offset = record["committed"] if record else 0
    digest = hashlib.sha256()
    if offset:
        with target.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    count, last_commit, last_time = offset, offset, time.monotonic()
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise Error("E_IO", "Encoding media tidak valid.")
    with target.open("ab" if offset else "wb") as stream:
        try:
            for chunk in response.iter_content(128 * 1024):
                stats["network_bytes"] += len(chunk)
                count += len(chunk)
                if count > cfg.max_bytes or (total is not None and count > total):
                    raise Error("E_IO", "Ukuran transfer melebihi batas.")
                stream.write(chunk)
                digest.update(chunk)
                progress.update(count, total)
                if (
                    record
                    and count < total
                    and (count - last_commit >= 4 * 1024**2 or time.monotonic() - last_time >= 2)
                ):
                    checkpoint(directory, record, stream, digest, count)
                    last_commit, last_time = count, time.monotonic()
            if not count or (total is not None and count != total):
                raise Error("E_IO", "Unduhan tidak lengkap.")
        except (requests.RequestException, Error):
            if record and offset < count < total and stream.tell() == count:
                checkpoint(directory, record, stream, digest, count)
            raise
    with target.open("rb") as stream:
        if stream.read(8)[4:] != b"ftyp":
            raise Error("E_INTEGRITY", "CDN tidak memberikan MP4 valid.")


def transfer(request, url, target, cfg, progress, media_id, provider, variant, root, enabled):
    stats = summary(enabled)
    identity = dict(
        media_id=media_id,
        provider=provider,
        variant=variant,
        root=str(root),
        source_url_sha256=url_digest(url),
    )
    key = hashlib.sha256(f"{media_id}:{provider}:{variant}".encode()).hexdigest()
    if not enabled:
        with request(url, cfg.timeout_read, stream=True) as response:
            if response.status_code in (403, 404):
                raise Error("E_EXPIRED", "Tautan media kedaluwarsa.")
            if response.status_code != 200:
                raise Error("E_PROVIDER", f"CDN HTTP {response.status_code}.")
            consume(response, target, cfg, progress, stats)
        return stats
    with publication_lock("resume-" + key, root), ExitStack() as locks:
        ws = workspace.Workspace(Path(root), create=False)
        if ws.exists:
            ws.reap(cfg, skip=("resume", key))
            locks.enter_context(ws.lock("resume-" + key))
        directory = ws.session("resume", key) if ws.exists else None
        previous = directory and workspace.safe(directory / "checkpoint.json", missing=True)
        record = load_record(directory, identity, cfg)
        if previous and not record:
            stats["restart_count"] += 1
        initial_offset = record["committed"] if record else 0
        for attempt in range(cfg.resume_max_attempts + 2):
            options = {}
            if record:
                stats["range_attempts"] += 1
                if stats["range_attempts"] > cfg.resume_max_attempts + 1:
                    break
                options = dict(
                    range_start=record["committed"],
                    if_range=record["etag"],
                    effective_url_sha256=record["effective_url_sha256"],
                )
            try:
                with request(url, cfg.timeout_read, stream=True, **options) as response:
                    if response.status_code in (403, 404):
                        clear(directory)
                        raise Error("E_EXPIRED", "Tautan media kedaluwarsa.")
                    if record and valid_range(response, record):
                        initial_offset = record["committed"]
                    if record and not valid_range(response, record):
                        record = None
                        clear(directory)
                        stats["restart_count"] += 1
                        initial_offset = 0
                        if response.status_code != 200:
                            if response.status_code not in (206, 416):
                                raise Error("E_PROVIDER", f"CDN HTTP {response.status_code}.")
                            continue
                    if record is None:
                        if response.status_code != 200:
                            raise Error("E_PROVIDER", f"CDN HTTP {response.status_code}.")
                        total = length(response.headers)
                        etag = response.headers.get("ETag")
                        effective = getattr(response, "effective_url_sha256", None)
                        if (
                            strong_etag(etag)
                            and isinstance(effective, str)
                            and total
                            and total <= cfg.max_bytes
                            and total <= cfg.resume_quota_bytes
                            and response.headers.get("Content-Encoding", "identity") == "identity"
                        ):
                            if not ws.exists:
                                ws = workspace.Workspace(Path(root))
                                locks.enter_context(ws.lock("resume-" + key))
                            proposed = dict(
                                identity=identity,
                                total=total,
                                committed=0,
                                etag=etag,
                                effective_url_sha256=effective,
                                prefix_sha256=hashlib.sha256().hexdigest(),
                                updated=time.time(),
                            )
                            directory = reserve(ws, key, proposed, cfg)
                            if directory:
                                record = proposed
                    part = directory / "media.part" if record else target
                    if record and workspace.safe(part, missing=True) and part.stat().st_nlink != 1:
                        raise Error("E_INTEGRITY", "Partial workspace tidak aman.")
                    consume(response, part, cfg, progress, stats, record, directory)
                    if record:
                        os.replace(part, target)
                        clear(directory)
                    stats.update(
                        resumed=bool(initial_offset),
                        bytes_resumed=initial_offset,
                    )
                    return stats
            except (requests.RequestException, Error) as exc:
                if (
                    isinstance(exc, Error)
                    and exc.code != "E_IO"
                    and not isinstance(exc, ProviderError)
                ):
                    clear(directory)
                    raise
                record = load_record(directory, identity, cfg)
                if not record and isinstance(exc, ProviderError):
                    raise
                if not record or attempt >= cfg.resume_max_attempts:
                    message = "Transfer terputus."
                    if record:
                        message += " RESUME_AVAILABLE"
                    failure = Error("E_IO", message)
                    failure.transfer = stats
                    failure.warnings = ["RESUME_AVAILABLE"] if record else []
                    raise failure from exc
        failure = Error(
            "E_IO",
            "Transfer tidak dapat dilanjutkan. RESUME_AVAILABLE"
            if record
            else "Transfer tidak dapat dilanjutkan.",
        )
        failure.transfer = stats
        failure.warnings = ["RESUME_AVAILABLE"] if record else []
        raise failure
