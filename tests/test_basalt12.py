import errno
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest
import requests
import test_update as fixtures
from PIL import Image
from test_download import URL, response
from test_update import PHOTO_URL, args, image_bytes

from tkdl import cache, download, duplicates, history, photos, preview, quality
from tkdl.cli import execute, main, parser
from tkdl.models import Error
from tkdl.web import Handler, ThreadingHTTPServer

photo_mocks = fixtures.photo_mocks
video_mocks = fixtures.video_mocks


def operation(*flags, url=URL):
    result, status = execute(args(*flags, url=url))
    assert status == 0, result
    return result


def detail(entry_id, verify=False):
    with closing(cache.connect()) as db:
        return history.detail(db, entry_id, verify)


def count():
    with closing(cache.connect()) as db:
        return db.execute("SELECT count(*) FROM history_entries").fetchone()[0]


def test_history_cli_empty_and_parameters(capsys):
    assert main(["--history", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "operation": "history",
        "entries": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }
    for flags in (
        ["--history", URL],
        ["--history", "--format", "auto"],
        ["--history", "--duplicate", "auto"],
        ["--history", "--provider", "auto"],
        ["--history", "--verify"],
        ["--history", "--history-id", "1", "--limit", "20"],
        ["--history", "--limit", "101"],
        ["--history", "--offset", "-1"],
        ["--search", "demo"],
        [URL, "--preview", "--dry-run"],
        ["--history", "--web"],
        ["--history", "--history-id", "0"],
    ):
        assert main([*flags, "--json"]) == 2, flags
        assert json.loads(capsys.readouterr().out)["error"] == "E_INPUT"
    assert main(["--history", "--history-id", "1", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["error"] == "E_HISTORY_NOT_FOUND"


def test_auto_reuse_keep_and_history(video_mocks, monkeypatch):
    cdn = video_mocks[2]
    first = operation()
    second = operation()
    assert first["download_status"] == "downloaded"
    assert (
        second["download_status"] == "reused" and second["duplicate_reason"] == "content_identical"
    )
    assert first["history_id"] == second["history_id"] and first["sha256"] == second["sha256"]
    assert cdn.call_count == 2 and count() == 1
    with monkeypatch.context() as patch:
        patch.setattr(quality, "locate", Mock(side_effect=AssertionError("probe on reuse")))
        reused = operation("--duplicate", "reuse")
    assert reused["duplicate_reason"] == "previous_verified" and cdn.call_count == 2
    kept = operation("--duplicate", "keep")
    assert kept["download_status"] == "downloaded" and Path(kept["path"]).name == "demo-123-1.mp4"
    assert count() == 2 and cdn.call_count == 3
    entry = detail(first["history_id"], True)
    assert entry["entry"]["result"]["quality"] == first["quality"]
    assert entry["verification"]["status"] == "verified"
    assert entry["entry"]["files"][0]["role"] == "video"
    with closing(cache.connect()) as db:
        assert db.execute("SELECT count(*) FROM downloads").fetchone()[0] == 2


def test_reuse_best_snapshot_and_options(video_mocks, tmp_path, monkeypatch):
    cdn = video_mocks[2]
    first = operation("--quality", "best")
    calls = cdn.call_count
    with monkeypatch.context() as patch:
        patch.setattr(quality, "locate", Mock(side_effect=AssertionError("probe on reuse")))
        reused = operation("--quality", "best", "--duplicate", "reuse")
    assert reused["history_id"] == first["history_id"] and cdn.call_count == calls
    assert reused["quality"] == first["quality"] and any(
        "BEST_REUSED" in w for w in reused["warnings"]
    )
    for flags in [
        ["--quality", "hd"],
        ["--quality", "best", "--provider", "tikwm"],
        ["--quality", "best", "--wm"],
        ["--quality", "best", "--title"],
        ["--quality", "best", "-o", str(tmp_path / "other")],
    ]:
        result = operation(*flags, "--duplicate", "reuse")
        assert result["download_status"] == "downloaded"
    assert count() == 6
    same = operation("--quality", "best", "--no-cache")
    assert same["history_id"] == first["history_id"]


def test_sidecar_and_changed_file(video_mocks):
    first = operation("--save-meta")
    path = Path(first["path"])
    entry = detail(first["history_id"], True)["entry"]
    assert [f["role"] for f in entry["files"]] == ["video", "metadata"]
    path.with_suffix(".json").unlink()
    assert detail(first["history_id"])["entry"]["file_status"] == "missing"
    second = operation("--save-meta", "--duplicate", "reuse")
    assert second["download_status"] == "downloaded" and second["history_id"] != first["history_id"]
    old = Path(second["path"])
    old.write_bytes(old.read_bytes()[:-1] + b"x")
    assert detail(second["history_id"])["entry"]["file_status"] == "present"
    assert detail(second["history_id"], True)["verification"]["status"] == "changed"
    third = operation("--save-meta", "--duplicate", "reuse")
    assert third["download_status"] == "downloaded" and third["path"] != second["path"]
    old.write_bytes(b"x")
    assert detail(second["history_id"])["entry"]["file_status"] == "changed"
    old.unlink()
    assert detail(second["history_id"])["entry"]["file_status"] == "missing"


def test_inconsistent_persisted_hash_is_not_reused(video_mocks):
    first = operation()
    with closing(cache.connect()) as db, db:
        db.execute(
            "UPDATE history_entries SET content_sha256='different' WHERE id=?",
            (first["history_id"],),
        )
    result = operation("--duplicate", "reuse")
    assert result["download_status"] == "downloaded" and count() == 2


def test_file_symlink_and_inaccessible(video_mocks, tmp_path, monkeypatch):
    first = operation()
    path = Path(first["path"])
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    try:
        path.symlink_to(outside)
    except OSError:
        # Windows may restrict file symlinks; a junction is tested separately.
        path.write_bytes(b"changed")
    assert detail(first["history_id"])["entry"]["file_status"] == "changed"
    assert operation("--duplicate", "reuse")["download_status"] == "downloaded"
    normal = Path(operation("--duplicate", "keep")["path"])
    original = Path.lstat

    def denied(self, *a, **kw):
        if self == normal:
            raise PermissionError()
        return original(self, *a, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", denied)
        with closing(cache.connect()) as db:
            entries = history.list_entries(db)["entries"]
        assert (
            next(e for e in entries if e["output_path"] == str(normal))["file_status"]
            == "inaccessible"
        )


def test_album_junction_or_symlink(photo_mocks, tmp_path):
    first = operation(url=PHOTO_URL)
    path = Path(first["path"])
    outside = tmp_path / "outside-album"
    path.rename(outside)
    if sys.platform == "win32":
        subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(path), str(outside)],
            check=True,
            capture_output=True,
            timeout=15,
        )
    else:
        path.symlink_to(outside, target_is_directory=True)
    try:
        assert detail(first["history_id"])["entry"]["file_status"] == "changed"
        result = operation("--duplicate", "reuse", url=PHOTO_URL)
        assert result["download_status"] == "downloaded" and result["path"] != first["path"]
        assert (outside / "001.jpg").is_file()
    finally:
        if sys.platform == "win32":
            path.rmdir()
        else:
            path.unlink()


@pytest.mark.parametrize("output", ["folder", "zip"])
def test_album_auto_reuse_manifest(photo_mocks, output):
    flags = ("--photo-output", output, "--with-audio", "--save-meta")
    first = operation(*flags, url=PHOTO_URL)
    second = operation(*flags, url=PHOTO_URL)
    assert second["history_id"] == first["history_id"] and count() == 1
    calls = photo_mocks[2].call_count
    assert (
        operation(*flags, "--duplicate", "reuse", url=PHOTO_URL)["history_id"]
        == first["history_id"]
    )
    assert photo_mocks[2].call_count == calls
    entry = detail(first["history_id"], True)
    assert entry["verification"]["status"] == "verified"
    assert [f["role"] for f in entry["entry"]["files"]].count("photo") == 3
    assert [f["role"] for f in entry["entry"]["files"]].count("audio") == 1
    assert [f["role"] for f in entry["entry"]["files"]].count("metadata") == 1
    assert entry["entry"]["content_sha256"]
    assert entry["entry"]["result"]["photo_count"] == 3
    kept = operation(*flags, "--duplicate", "keep", url=PHOTO_URL)
    assert kept["path"] != first["path"] and count() == 2


def test_zip_duplicate_ignores_container_timestamp(photo_mocks, monkeypatch):
    first = operation("--photo-output", "zip", url=PHOTO_URL)
    original = photos.make_zip
    hashes = []

    def repack(folder, files, sidecar):
        path = original(folder, files, sidecar)
        with zipfile.ZipFile(path) as archive:
            inputs = [(name, archive.read(name)) for name in archive.namelist()]
        with zipfile.ZipFile(path, "w") as archive:
            for name, content in inputs:
                archive.writestr(zipfile.ZipInfo(name, (2001, 1, 1, 0, 0, 0)), content)
        hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
        return path

    monkeypatch.setattr(photos, "make_zip", repack)
    second = operation("--photo-output", "zip", url=PHOTO_URL)
    assert hashes[0] != first["sha256"]
    assert second["history_id"] == first["history_id"] and second["sha256"] == first["sha256"]
    Path(first["path"]).write_bytes(b"broken")
    assert (
        operation("--photo-output", "zip", "--duplicate", "reuse", url=PHOTO_URL)["download_status"]
        == "downloaded"
    )


def test_album_changes_and_incomplete(photo_mocks, monkeypatch):
    first = operation(url=PHOTO_URL)
    path = Path(first["path"])
    (path / ".sift-incomplete").touch()
    assert detail(first["history_id"])["entry"]["file_status"] == "incomplete"
    next_result = operation("--duplicate", "reuse", url=PHOTO_URL)
    assert next_result["download_status"] == "downloaded"
    (Path(next_result["path"]) / "002.webp").unlink()
    assert detail(next_result["history_id"])["entry"]["file_status"] == "missing"
    audio = operation("--with-audio", url=PHOTO_URL)
    assert audio["download_status"] == "downloaded"
    monkeypatch.setattr(
        download.ffmpeg,
        "convert",
        lambda _, src, dst: dst.write_bytes(src.read_bytes() + b"converted"),
    )
    photo_mocks[3]["audio"] = b"ID3new-audio"
    new_audio = operation("--with-audio", url=PHOTO_URL)
    assert new_audio["history_id"] != audio["history_id"]
    buf = io.BytesIO()
    Image.new("RGB", (8, 12), (10, 20, 30)).save(buf, "JPEG")
    photo_mocks[3]["jpeg"] = buf.getvalue()
    changed = operation("--with-audio", url=PHOTO_URL)
    assert changed["history_id"] != new_audio["history_id"]
    assert (
        operation("--photo-output", "zip", "--with-audio", url=PHOTO_URL)["download_status"]
        == "downloaded"
    )


def test_mp3_reuse_skips_ffmpeg(photo_mocks, monkeypatch):
    first = operation("-f", "mp3", url=PHOTO_URL)
    calls = photo_mocks[2].call_count
    monkeypatch.setattr(download.ffmpeg, "locate", Mock(side_effect=AssertionError("ffmpeg")))
    second = operation("-f", "mp3", "--duplicate", "reuse", url=PHOTO_URL)
    assert first["history_id"] == second["history_id"] and photo_mocks[2].call_count == calls
    assert detail(first["history_id"], True)["entry"]["files"][0]["role"] == "audio"


def legacy_database(path, rows, version):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(
            cache.SCHEMA
            if version == 2
            else """
            CREATE TABLE downloads(video_id TEXT NOT NULL,path TEXT NOT NULL,sha256 TEXT,bytes INTEGER,at INTEGER NOT NULL);
            CREATE TABLE videos(video_id TEXT PRIMARY KEY,provider TEXT NOT NULL,meta_json TEXT NOT NULL,fetched_at INTEGER NOT NULL);
        """
        )
        db.executemany("INSERT INTO downloads VALUES(?,?,?,?,?)", rows)
        db.execute(f"PRAGMA user_version = {version}")


@pytest.mark.parametrize("version", [0, 2])
def test_legacy_migration_and_exact_reuse(video_mocks, tmp_path, version):
    folder = tmp_path / "out"
    folder.mkdir()
    path = folder / "demo-123.mp4"
    media = b"0000ftypisom1"
    path.write_bytes(media)
    album = folder / "001.jpg"
    album.write_bytes(image_bytes())
    rows = [
        ("123", str(path), hashlib.sha256(media).hexdigest(), len(media), 1234),
        ("456", str(album), None, album.stat().st_size, 1235),
    ]
    legacy_database(cache.database_dir() / "sift.sqlite3", rows, version)
    with closing(cache.connect(dry=True)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("SELECT count(*) FROM history_entries").fetchone()[0] == 2
    with closing(sqlite3.connect(cache.database_dir() / "sift.sqlite3")) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == version
    for _ in range(2):
        with closing(cache.connect()) as db:
            entries = history.list_entries(db)["entries"]
            assert len(entries) == 2 and entries[0]["legacy"] and entries[0]["title"] is None
            assert entries[0]["file_status"] == "unverified"
            assert db.execute("SELECT * FROM downloads ORDER BY at").fetchall() == rows
    media_result = operation("--duplicate", "reuse")
    assert (
        media_result["download_status"] == "reused"
        and media_result["duplicate_reason"] == "content_identical"
    )
    assert video_mocks[2].call_count == 1 and count() == 2


def test_migration_rollback(tmp_path, monkeypatch):
    path = cache.database_dir() / "sift.sqlite3"
    legacy_database(path, [("id", str(tmp_path / "file.mp4"), "digest", 4, 1234)], 2)
    original = cache.migrate_history
    with monkeypatch.context() as patch:

        def broken(db):
            original(db)
            raise sqlite3.OperationalError("interrupted")

        patch.setattr(cache, "migrate_history", broken)
        with pytest.raises(sqlite3.Error):
            cache.connect()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name='history_entries'"
        ).fetchall()
    assert count() == 1


def test_history_and_legacy_rows_share_transaction(video_mocks, monkeypatch):
    original = cache.record_many

    def broken(db, media_id, files, *, entry, members):
        return original(
            db, media_id, files, entry=entry, members=[members[0] | {"role": "invalid"}]
        )

    monkeypatch.setattr(cache, "record_many", broken)
    result, status = execute(args())
    assert status == 4 and result["error"] == "E_IO" and Path(result["path"]).is_file()
    with closing(cache.connect()) as db:
        assert db.execute("SELECT count(*) FROM history_entries").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM downloads").fetchone()[0] == 0


def test_publication_lock_timeout_does_not_retry_photo_provider(photo_mocks, monkeypatch, tmp_path):
    def blocked(*a, **kw):
        raise OSError(errno.EACCES, "busy")

    if sys.platform == "win32":
        import msvcrt

        monkeypatch.setattr(msvcrt, "locking", blocked)
    else:
        import fcntl

        monkeypatch.setattr(fcntl, "flock", blocked)
    monkeypatch.setattr(duplicates, "LOCK_TIMEOUT", 0)
    result, status = execute(args(url=PHOTO_URL))
    assert status == 4 and result["error"] == "E_IO"
    assert not photo_mocks[1].called and count() == 0
    assert not list((tmp_path / "out").iterdir())


def test_history_search_pagination_and_literal_wildcards(video_mocks):
    provider = video_mocks[0]
    provider.return_value = replace(provider.return_value, title="Café 100%_demo", author="Creator")
    first = operation("--title")
    second = operation("--duplicate", "keep")
    with closing(cache.connect()) as db:
        for query in ("CAFÉ", "100%_", "cReAtOr", "123", "demo"):
            assert history.list_entries(db, query)["total"] == 2
        for query in ("%", "_", "' OR 1=1 --"):
            expected = 2 if query in ("%", "_") else 0
            assert history.list_entries(db, query)["total"] == expected
        assert history.list_entries(db, "", "photo")["total"] == 0
        a = history.list_entries(db, limit=1, offset=0)
        b = history.list_entries(db, limit=1, offset=1)
        assert a["entries"][0]["id"] == second["history_id"]
        assert b["entries"][0]["id"] == first["history_id"]
        assert a["total"] == b["total"] == 2


def test_preview_and_dry_run(video_mocks, tmp_path):
    result = operation("--preview", "--quality", "best")
    assert result["operation"] == "preview" and result["quality_status"] == "pending"
    assert len(result["candidates"]) == 4 and "https://example.org" not in json.dumps(result)
    assert result["thumbnail"] is None and not video_mocks[2].called
    assert count() == 0 and not (tmp_path / "out").exists()
    first = operation("--quality", "best")
    calls = video_mocks[2].call_count
    result = operation("--preview", "--quality", "best")
    assert result["previous_downloads"][0]["history_id"] == first["history_id"]
    assert result["previous_downloads"][0]["matches_request"] is True
    assert not result["previous_downloads"][0]["verified"]
    assert video_mocks[2].call_count == calls and count() == 1
    preview_other = operation("--preview", "--quality", "best", "-o", str(tmp_path / "other"))
    assert not preview_other["previous_downloads"][0]["matches_request"]
    dry = operation("--dry-run", "--quality", "best")
    assert dry["previous_downloads_count"] == 1 and video_mocks[2].call_count == calls


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_thumbnail_bounded(format, monkeypatch):
    media = image_bytes(format)
    monkeypatch.setattr(preview, "media_request", Mock(return_value=response(body=media)))
    data = preview.thumbnail_data("https://example.org/cover", 60)
    assert data.startswith("data:image/jpeg;base64,")
    import base64

    with Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1]))) as picture:
        assert max(picture.size) <= 320 and picture.format == "JPEG"


def test_thumbnail_failure_limits_and_fallback(photo_mocks, monkeypatch):
    source = photo_mocks[0].return_value
    monkeypatch.setattr(
        preview,
        "media_request",
        Mock(
            side_effect=[
                response(body=b"<html>"),
                response(body=image_bytes("PNG")),
            ]
        ),
    )
    source = replace(source, cover_url="https://example.org/cover")
    assert preview.get_thumbnail(source, 60).startswith("data:image/jpeg;base64,")
    for body, length in [
        (b"", preview.THUMBNAIL_BYTES + 1),
        (b"x" * (preview.THUMBNAIL_BYTES + 1), None),
        (b"<html>", None),
    ]:
        mocked = response(body=body, length=length)
        if length is None:
            mocked.headers = {}
        monkeypatch.setattr(preview, "media_request", Mock(return_value=mocked))
        with pytest.raises(Error):
            preview.thumbnail_data("https://example.org/cover", 60)
    monkeypatch.setattr(
        preview, "media_request", Mock(side_effect=Error("E_IO", "local redirect rejected"))
    )
    options = args("--preview", url=PHOTO_URL)
    options.thumbnail = True
    result, status = execute(options)
    assert status == 0 and result["thumbnail"] is None
    assert any("THUMBNAIL_UNAVAILABLE" in item for item in result["warnings"])
    assert not photo_mocks[2].called and count() == 0


def test_thumbnail_pixel_limit(monkeypatch):
    monkeypatch.setattr(preview, "THUMBNAIL_PIXELS", 1)
    monkeypatch.setattr(preview, "media_request", Mock(return_value=response(body=image_bytes())))
    with pytest.raises(Error):
        preview.thumbnail_data("https://example.org/cover", 60)


def test_preview_photo_formats(photo_mocks):
    result = operation("--preview", url=PHOTO_URL)
    assert result["photo_count"] == 3 and result["formats_available"] == ["photo", "mp3"]
    photo_mocks[0].return_value = replace(photo_mocks[0].return_value, audio_url=None)
    result = operation("--preview", "--no-cache", url=PHOTO_URL)
    assert result["formats_available"] == ["photo"] and not result["audio_available"]


@pytest.mark.parametrize("legacy", [False, True])
def test_simultaneous_processes_migrate_and_publish(tmp_path, legacy):
    root = tmp_path / "shared"
    root.mkdir()
    if legacy:
        legacy_database(
            root / ".cache/tkdl/sift.sqlite3", [("old", str(root / "old.mp4"), None, 4, 123)], 2
        )
    script = """
import sys,time,json
from pathlib import Path
from tkdl import download,quality
from tkdl.cli import execute,parser
from tkdl.models import MediaMeta,Variant
from tkdl.providers import tikwm
root=Path(sys.argv[1])
number=sys.argv[2]
Path.home=staticmethod(lambda:root)
tikwm.TikWM.fetch=lambda self,url:MediaMeta("123","demo","demo",1,None,[Variant("mp4_nowm","https://example.org/video")],None,"tikwm")
quality.locate=lambda cfg:None
def transfer(url,path,cfg,progress,**kw):
    path.write_bytes(b"0000ftypisom")
    (root/("ready-"+number)).touch()
    deadline=time.monotonic()+15
    while len(list(root.glob("ready-*")))<2:
        if time.monotonic()>deadline:raise RuntimeError("barrier timeout")
        time.sleep(.05)
download.transfer=transfer
result,status=execute(parser().parse_args(["https://www.tiktok.com/@demo/video/123","--provider","tikwm","-q","-o",str(root/"out")]))
print(json.dumps(result))
sys.exit(status)
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(root), str(i)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for i in range(2)
    ]
    try:
        results = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=25)
            assert process.returncode == 0, (stdout, stderr)
            results.append(json.loads(stdout))
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()
    assert {r["download_status"] for r in results} == {"downloaded", "reused"}
    assert results[0]["history_id"] == results[1]["history_id"]
    assert len(list((root / "out").iterdir())) == 1
    with closing(sqlite3.connect(root / ".cache/tkdl/sift.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM history_entries").fetchone()[0] == 1 + int(legacy)
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3


def test_web_history_preview_and_limits(video_mocks, monkeypatch):
    first = operation()
    monkeypatch.setattr(preview, "get_thumbnail", lambda *a: None)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.options = parser().parse_args(["--web"])
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with requests.Session() as client:
                client.trust_env = False
                assert client.post(base + "/history", json={}).status_code == 403
                client.headers["Origin"] = base

                def post(endpoint, data):
                    return client.post(base + endpoint, json=data)

                assert post("/history", {}).json()["total"] == 1
                entry = post("/history/detail", {"id": first["history_id"], "verify": True}).json()
                assert entry["verification"]["status"] == "verified"
                assert post("/history/detail", {"id": 999}).status_code == 404
                for endpoint, payload in [
                    ("/history", {"limit": 101}),
                    ("/history", {"path": "C:/evil"}),
                    ("/history", {"limit": None}),
                    ("/history/detail", {"id": 1, "verify": "yes"}),
                    ("/download", {"url": URL, "format": "auto", "duplicate": "x"}),
                ]:
                    assert post(endpoint, payload).status_code == 400
                p = post("/preview", {"url": URL, "format": "auto"}).json()
                assert p["operation"] == "preview" and p["previous_downloads"][0]["matches_request"]
                reused = post("/download", {"url": URL, "mode": "mp4", "duplicate": "reuse"}).json()
                assert reused["download_status"] == "reused"
                assert Handler.workers.acquire(False) and Handler.workers.acquire(False)
                try:
                    assert post("/history", {}).status_code == 200
                    assert post("/history/detail", {"id": 1, "verify": True}).status_code == 429
                    assert post("/preview", {"url": URL, "format": "auto"}).status_code == 429
                finally:
                    Handler.workers.release()
                    Handler.workers.release()
                client.headers["Origin"] = "http://evil.example"
                assert post("/history", {}).status_code == 403
        finally:
            server.shutdown()
            worker.join()
