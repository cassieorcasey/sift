"""Basalt 1.5 controlled media, comparison lifecycle and HTTP continuation."""

import hashlib
import json
import shutil
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
import requests
from test_download import URL, response

from tkdl import audit, cache, comparison, download, history, inspection, resume
from tkdl.cli import execute, parser
from tkdl.config import Config
from tkdl.http import MediaResponse, url_digest
from tkdl.models import Error, MediaMeta, Variant
from tkdl.output import Progress
from tkdl.web import Handler
from tkdl.web import ThreadingHTTPServer as SiftServer


def invoke(*args):
    return execute(parser().parse_args([*args, "--quiet"]))


@pytest.fixture
def media(tmp_path):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("FFmpeg and FFprobe are required")
    files = {}
    for name, color, size in (("low", "red", "160x90"), ("high", "blue", "320x180")):
        out = tmp_path / f"{name}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color={color}:s={size}:r=30000/1001:d=1.2",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=48000:cl=stereo",
                "-shortest",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(out),
            ],
            check=True,
        )
        files[name] = out
    return files


def test_framehash_and_sync(media):
    p = inspection.inspect("ffprobe", media["low"], Config())
    r = audit.deep("ffmpeg", media["low"], p, Config())
    assert r["status"] == "complete", r
    assert r["potential_freeze_count"] == 1 and r["identical_ratio"] > 0.7
    assert p["av_sync"]["status"] == "aligned"
    limited = audit.deep("ffmpeg", media["low"], p, Config(audit_max_frames=5))
    assert limited["status"] == "limited" and limited["frames_checked"] == 5


def test_timeline_and_offset():
    t = inspection.Timeline(Fraction(1, 90000))
    for i in range(20):
        t.push(dict(best_effort_timestamp=i * 3003 + (6006 if i > 10 else 0), duration=3003))
    r = t.finish(True)
    assert r["gap_count"] == 1 and r["gap_scope"] == "consistent_cadence"
    v = dict(start_s="0/1", end_s="1/1", stream_index=0, timestamp_anomalies=0)
    a = dict(
        start_s="1/4",
        end_s="1/1",
        stream_index=1,
        missing_timestamp_count=0,
        discontinuities=0,
        decoded_frames=1,
        sample_count=1,
    )
    assert audit.sync_summary(v, [a], True)["status"] == "large_offset"


@pytest.fixture
def mock_provider(media, monkeypatch):
    variants = [
        Variant("mp4_nowm", "https://cdn.example/low"),
        Variant("mp4_hd", "https://cdn.example/high"),
    ]
    meta = MediaMeta("123", "Demo", "demo", 1, None, variants, None, "tikwm")
    monkeypatch.setattr(
        download.providers, "fetch_one", lambda *a, **kw: replace(meta, provider=a[-1])
    )
    calls = []

    def request(url, *a, **kw):
        calls.append(url)
        return response(body=media[url.split("/")[-1]].read_bytes())

    monkeypatch.setattr(download, "request", request)
    return calls


def test_manual_selection_receipt(media, mock_provider, tmp_path):
    report, status = invoke(URL, "--compare", "--audit", "--save-meta")
    assert status == 0, report
    assert len(report["candidates"]) == 2 and len(mock_provider) == 2
    assert "cdn.example" not in json.dumps(report) and ".part" not in json.dumps(report)
    candidate = next(c for c in report["candidates"] if c["width"] == 160)
    assert report["recommended_id"] != candidate["candidate_id"]
    with cache.connect() as db:
        assert db.execute("SELECT count(*) FROM history_entries").fetchone()[0] == 0
    key = report["comparison_id"]
    result, status = invoke("--choose", key, "--candidate", candidate["candidate_id"])
    assert status == 0, result
    assert result["selection_mode"] == "manual"
    assert Path(result["path"]).read_bytes() == media["low"].read_bytes()
    assert result["integrity_status"] == "source_verified"
    assert result["frame_integrity"]["status"] == "complete"
    again, status = invoke("--choose", key, "--candidate", candidate["candidate_id"])
    assert status == 0 and again == result and len(mock_provider) == 2
    assert (
        invoke("--choose", key, "--candidate", report["recommended_id"])[0]["error"]
        == "E_COMPARISON_STALE"
    )
    assert not list((tmp_path / "out" / ".sift-work" / "comparisons" / key).glob("*.part"))


def test_strict_quota_cancel(media, mock_provider, monkeypatch):
    report, status = invoke(
        URL, "--compare", "--reference", str(media["low"]), "--require-original"
    )
    assert status == 0, report
    assert sum(c["selectable"] for c in report["candidates"]) == 1
    assert str(media["low"]) not in json.dumps(report)
    second, status = invoke(URL, "--compare")
    assert status == 0
    assert invoke(URL, "--compare")[0]["error"] == "E_BUSY"
    assert invoke("--cancel-comparison", second["comparison_id"])[1] == 0
    assert invoke("--cancel-comparison", report["comparison_id"])[1] == 0
    monkeypatch.setenv("TKDL_COMPARISON_MAX_CANDIDATES", "1")
    limited, status = invoke(URL, "--compare")
    assert status == 0 and "COMPARISON_PARTIAL" in limited["warnings"]


@pytest.mark.parametrize("flag", ["--quality best", "--format photo", "--photos 1", "--hd"])
def test_invalid_comparison(flag):
    assert invoke(URL, "--compare", *flag.split())[1] == 2


class Response:
    def __init__(self, status, body, headers, url, interrupted=False):
        self.status_code, self.body, self.headers = status, body, headers
        self.effective_url_sha256 = url_digest(url)
        self.interrupted = interrupted

    def iter_content(self, _):
        yield self.body
        if self.interrupted:
            raise Error("E_IO", "connection interrupted")


@pytest.mark.parametrize(
    "reply", ["range", "full", "bad_range", "etag", "target", "416", "encoding"]
)
def test_resume_interrupted(tmp_path, reply):
    root = tmp_path / "out"
    root.mkdir()
    path = root / "final.part"
    url = "https://cdn.example/video"
    data = b"0000ftyp" + b"0123456789" * 10000
    prefix = 20000
    calls = []
    headers = {"ETag": '"v1"', "Content-Length": str(len(data))}
    cfg = Config(output_dir=root, resume_max_attempts=2)

    @contextmanager
    def request(source, timeout, **kw):
        calls.append(kw)
        if len(calls) == 1:
            yield Response(200, data[:prefix], headers, url, True)
        elif "range_start" in kw and reply != "full":
            start = kw["range_start"]
            assert start == prefix
            cr = f"bytes {start}-{len(data) - 1}/{len(data)}" if reply == "range" else "bytes 1-2/3"
            updated = headers | {"Content-Range": cr, "Content-Length": str(len(data) - start)}
            if reply in ("etag", "target", "416", "encoding"):
                updated["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
            if reply == "etag":
                updated["ETag"] = '"v2"'
            if reply == "encoding":
                updated["Content-Encoding"] = "gzip"
            yield Response(
                416 if reply == "416" else 206,
                data[start:],
                updated,
                "https://cdn.example/changed" if reply == "target" else url,
            )
        else:
            yield Response(200, data, headers, url)

    stats = resume.transfer(
        request, url, path, cfg, Progress(True), "123", "tikwm", "mp4_hd", root, True
    )
    assert path.read_bytes() == data
    assert stats["range_attempts"] == 1
    assert stats["resumed"] is (reply == "range")
    assert stats["restart_count"] == (reply != "range")
    assert stats["network_bytes"] >= len(data)
    assert not list((root / ".sift-work" / "resume").rglob("media.part"))
    assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(data).digest()


def test_resume_checkpoint_retry_and_prefix(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    url = "https://cdn.example/video"
    data = b"0000ftyp" + b"x" * 50000
    prefix = 15000
    cfg = Config(output_dir=root, resume_max_attempts=0)
    headers = {"Content-Length": str(len(data)), "ETag": '"strong"'}

    @contextmanager
    def interrupted(*args, **kwargs):
        yield Response(200, data[:prefix], headers, url, True)

    with pytest.raises(Error, match="RESUME_AVAILABLE"):
        resume.transfer(
            interrupted,
            url,
            root / "first",
            cfg,
            Progress(True),
            "123",
            "tikwm",
            "mp4_hd",
            root,
            True,
        )
    part = next((root / ".sift-work" / "resume").rglob("media.part"))
    with part.open("ab") as f:
        f.write(b"uncommitted tail")

    @contextmanager
    def resumed(*args, **kwargs):
        start = kwargs["range_start"]
        assert start == prefix
        yield Response(
            206,
            data[start:],
            headers
            | {
                "Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}",
                "Content-Length": str(len(data) - start),
            },
            url,
        )

    stats = resume.transfer(
        resumed, url, root / "second", cfg, Progress(True), "123", "tikwm", "mp4_hd", root, True
    )
    assert (root / "second").read_bytes() == data
    assert stats["network_bytes"] == len(data) - prefix and stats["bytes_resumed"] == prefix


@pytest.mark.parametrize("etag", [None, 'W/"weak"'])
def test_weak_or_missing_validator(tmp_path, etag):
    root = tmp_path / "out"
    root.mkdir()
    url = "https://cdn.example/video"
    data = b"0000ftyp" + b"x" * 5000
    headers = {"Content-Length": str(len(data))}
    if etag:
        headers["ETag"] = etag

    @contextmanager
    def request(*args, **kwargs):
        assert "range_start" not in kwargs
        yield Response(200, data, headers, url)

    result = resume.transfer(
        request,
        url,
        root / "out.part",
        Config(),
        Progress(True),
        "123",
        "tikwm",
        "mp4_hd",
        root,
        True,
    )
    assert not result["resumed"] and not (root / ".sift-work").exists()


def test_tamper_and_expiry(media, mock_provider, tmp_path):
    report, status = invoke(URL, "--compare")
    assert status == 0
    session = tmp_path / "out" / ".sift-work" / "comparisons" / report["comparison_id"]
    manifest = json.loads((session / "manifest.json").read_text("utf8"))
    candidate = manifest["candidates"][0]
    (session / candidate["file_name"]).write_bytes(b"changed")
    result, status = invoke(
        "--choose", report["comparison_id"], "--candidate", candidate["candidate_id"]
    )
    assert status == 3 and result["error"] == "E_COMPARISON_STALE"
    manifest["expires_at"] = 0
    (session / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    result, status = invoke(
        "--choose", report["comparison_id"], "--candidate", candidate["candidate_id"]
    )
    assert status == 3 and not list(session.glob("*.part"))


def test_audited_automatic_reuse(media, mock_provider):
    initial, status = invoke(URL, "--quality", "source")
    assert status == 0 and initial["frame_integrity"]["status"] == "not_run"
    count = len(mock_provider)
    audited, status = invoke(URL, "--quality", "source", "--audit", "--duplicate", "reuse")
    assert (
        status == 0
        and len(mock_provider) > count
        and audited["history_id"] == initial["history_id"]
    )
    assert audited["frame_integrity"]["status"] == "complete"
    count = len(mock_provider)
    reused, status = invoke(URL, "--quality", "source", "--audit", "--duplicate", "reuse")
    assert status == 0 and len(mock_provider) == count and reused["transfer"]["network_bytes"] == 0


def test_loopback_resume(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    data = b"0000ftyp" + b"0123456789" * 100_000
    prefix = 200_000
    calls = []

    class CDN(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(dict(self.headers))
            offset = 0
            if "Range" in self.headers:
                offset = int(self.headers["Range"].removeprefix("bytes=").removesuffix("-"))
                assert self.headers["If-Range"] == '"fixture-v1"'
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {offset}-{len(data) - 1}/{len(data)}")
            else:
                self.send_response(200)
            self.send_header("ETag", '"fixture-v1"')
            self.send_header("Content-Length", str(len(data) - offset))
            self.end_headers()
            self.wfile.write(data[offset:] if offset else data[:prefix])
            self.wfile.flush()
            self.close_connection = True

    with ThreadingHTTPServer(("127.0.0.1", 0), CDN) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/fixture"

        @contextmanager
        def transport(
            url, timeout, *, stream, range_start=None, if_range=None, effective_url_sha256=None
        ):
            headers = {"Accept-Encoding": "identity"}
            if range_start is not None and effective_url_sha256 == url_digest(url):
                headers.update(Range=f"bytes={range_start}-", **{"If-Range": if_range})
            with requests.Session() as session:
                with session.get(url, stream=stream, headers=headers, timeout=timeout) as r:
                    yield MediaResponse(r, timeout, url)

        try:
            stats = resume.transfer(
                transport,
                url,
                root / "out.part",
                Config(),
                Progress(True),
                "123",
                "tikwm",
                "mp4_hd",
                root,
                True,
            )
            assert (root / "out.part").read_bytes() == data
            assert len(calls) == 2 and int(calls[1]["Range"][6:-1]) == prefix
            assert stats["network_bytes"] == len(data) and stats["bytes_resumed"] == prefix
        finally:
            server.shutdown()
            thread.join()


def test_comparison_api(media, mock_provider):
    with SiftServer(("127.0.0.1", 0), Handler) as server:
        server.options = parser().parse_args(["--web"])
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with requests.Session() as client:
                payload = dict(url=URL, format="mp4", audit=True)
                assert client.post(base + "/compare", json=payload).status_code == 403
                client.headers["Origin"] = base
                assert (
                    client.post(base + "/compare", json=payload | {"resume": "true"}).status_code
                    == 400
                )
                report = client.post(base + "/compare", json=payload).json()
                key = report["comparison_id"]
                candidate = report["recommended_id"]
                assert (
                    client.post(
                        base + "/compare/select",
                        json=dict(comparison_id=key, candidate_id="c-" + "0" * 24),
                    ).status_code
                    == 404
                )
                select = dict(comparison_id=key, candidate_id=candidate)
                result = client.post(base + "/compare/select", json=select)
                assert result.status_code == 200 and result.json()["selection_mode"] == "manual"
                assert client.post(base + "/compare/select", json=select).json() == result.json()
                assert (
                    client.post(base + "/compare/cancel", json=dict(comparison_id=key)).status_code
                    == 409
                )
        finally:
            server.shutdown()
            thread.join()


def test_concurrent_selection(media, mock_provider):
    report, status = invoke(URL, "--compare", "--duplicate", "keep")
    assert status == 0
    flags = ("--choose", report["comparison_id"], "--candidate", report["recommended_id"])
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: invoke(*flags), range(2)))
    assert results[0] == results[1] and results[0][1] == 0
    assert len(mock_provider) == 2
    with cache.connect() as db:
        assert db.execute("SELECT count(*) FROM history_entries").fetchone()[0] == 1


def test_publication_recovery(media, mock_provider, monkeypatch, tmp_path):
    report, status = invoke(URL, "--compare", "--duplicate", "keep")
    assert status == 0
    flags = ("--choose", report["comparison_id"], "--candidate", report["recommended_id"])
    original = comparison.receipt

    def interrupt(*args, **kwargs):
        raise OSError("receipt unavailable")

    monkeypatch.setattr(comparison, "receipt", interrupt)
    assert invoke(*flags)[1] == 4
    monkeypatch.setattr(comparison, "receipt", original)
    result, status = invoke(*flags)
    assert status == 0 and result["history_id"] > 0
    assert len(list((tmp_path / "out").glob("*.mp4"))) == 1


def test_publication_without_history(media, mock_provider, monkeypatch, tmp_path):
    report, status = invoke(URL, "--compare", "--duplicate", "keep")
    assert status == 0
    flags = ("--choose", report["comparison_id"], "--candidate", report["recommended_id"])

    def interrupt(*args, **kwargs):
        raise sqlite3.OperationalError("history unavailable")

    monkeypatch.setattr(history, "record_result", interrupt)
    first, status = invoke(*flags)
    assert status == 4 and "path" in first
    second, status = invoke(*flags)
    assert status == 4 and second["path"] == first["path"]
    assert len(list((tmp_path / "out").glob("*.mp4"))) == 1


def test_workspace_marker_conflict(mock_provider, tmp_path):
    workspace = tmp_path / "out" / ".sift-work"
    workspace.mkdir(parents=True)
    item = workspace / "untouched.txt"
    item.write_text("owned by user")
    result, status = invoke(URL, "--compare")
    assert status == 4 and result["error"] == "E_IO"
    assert item.read_text() == "owned by user"


def test_cli_safe_session_id(mock_provider, monkeypatch):
    tokens = iter(["-" + "x" * 31, "a" * 32])
    monkeypatch.setattr(comparison.secrets, "token_urlsafe", lambda _: next(tokens))
    report, status = invoke(URL, "--compare")
    assert status == 0 and report["comparison_id"] == "a" * 32
    assert invoke("--cancel-comparison", report["comparison_id"])[1] == 0
