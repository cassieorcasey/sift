import hashlib
import io
import json
import os
import sqlite3
import zipfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image
from test_download import URL, response

from tkdl import cache, download, http, photos, quality
from tkdl.cli import execute, parser
from tkdl.models import Error, MediaMeta, Photo, ProviderError, Variant, VideoQuality
from tkdl.providers import tiktokio, tikwm
from tkdl.resolver import resolve

PHOTO_URL = URL.replace("/video/", "/photo/")


def image_bytes(format="JPEG"):
    stream = io.BytesIO()
    Image.new("RGB", (8, 12), (30, 100, 200)).save(stream, format=format)
    return stream.getvalue()


def args(*flags, url=URL):
    return parser().parse_args([url, "-q", *flags])


@pytest.mark.live
@pytest.mark.parametrize("provider", [tikwm.TikWM, tiktokio.TikTokio])
def test_live_album_contract(provider):
    url = os.environ.get("TKDL_LIVE_PHOTO_URL")
    if not url:
        pytest.skip("Set TKDL_LIVE_PHOTO_URL to an authorized public photo post.")
    canonical, media_id, hint = resolve(url)
    media = provider().fetch(canonical)
    assert hint == media.media_type == "photo" and media.id == media_id
    assert media.photos and [photo.index for photo in media.photos] == list(
        range(1, len(media.photos) + 1)
    )


@pytest.mark.parametrize("sample,count", [(1, 2), (2, 2), (3, 7)])
def test_live_photo_fixtures(fixture, sample, count):
    wm_data = json.loads(fixture(f"tikwm_photo_live_{sample}.json"))
    wm = tikwm.parse(wm_data)
    html = fixture(f"tiktokio_photo_live_{sample}.html")
    io = tiktokio.parse(html, PHOTO_URL)
    for media in (wm, io):
        assert media.media_type == "photo" and media.audio_url and not media.variants
        assert [p.index for p in media.photos] == list(range(1, count + 1))
    assert io.photos[0].url != io.cover_url
    wm_data["data"]["images"][0] = None
    with pytest.raises(ProviderError):
        tikwm.parse(wm_data)
    with pytest.raises(ProviderError):
        tiktokio.parse(html.replace("Download Image 1", "Download Image 5"), PHOTO_URL)


def test_tiktokio_cover_only(fixture):
    html = fixture("tiktokio_photo_live_1.html").replace("images-grid", "unsupported")
    with pytest.raises(ProviderError) as exc:
        tiktokio.parse(html, PHOTO_URL)
    assert exc.value.code == "E_UNSUPPORTED_MEDIA"
    with pytest.raises(ProviderError) as exc:
        tiktokio.parse(fixture("tiktokio_success.html"), PHOTO_URL)
    assert exc.value.code == "E_UNSUPPORTED_MEDIA"


@pytest.fixture
def photo_mocks(monkeypatch):
    media = MediaMeta(
        "123",
        "Album",
        "demo",
        None,
        None,
        [],
        "https://example.org/audio",
        "tikwm",
        "photo",
        [
            Photo(1, "https://example.org/jpeg"),
            Photo(2, "https://example.org/webp"),
            Photo(3, "https://example.org/png"),
        ],
    )
    wm = Mock(return_value=media)
    alternate = replace(media, provider="tiktokio")
    io_provider = Mock(return_value=alternate)
    data = {
        "jpeg": image_bytes("JPEG"),
        "webp": image_bytes("WEBP"),
        "png": image_bytes("PNG"),
        "audio": b"ID3original",
    }
    cdn = Mock(side_effect=lambda url, *a, **kw: response(body=data[url.rsplit("/", 1)[1]]))
    monkeypatch.setattr(tikwm.TikWM, "fetch", wm)
    monkeypatch.setattr(tiktokio.TikTokio, "fetch", io_provider)
    monkeypatch.setattr(download, "request", cdn)
    monkeypatch.setattr(download.ffmpeg, "locate", lambda _: "ffmpeg")
    monkeypatch.setattr(
        download.ffmpeg, "convert", lambda _, src, dst: dst.write_bytes(b"ID3converted")
    )
    return wm, io_provider, cdn, data


@pytest.mark.parametrize("output", ["folder", "zip"])
def test_album_roundtrip(photo_mocks, output, tmp_path):
    _, _, _, media = photo_mocks
    result, status = execute(
        args("--photo-output", output, "--with-audio", "--save-meta", url=PHOTO_URL)
    )
    assert status == 0, result
    path = Path(result["path"])
    assert result["media_type"] == "photo" and result["photo_count"] == 3
    assert result["audio_included"]
    names = [f["name"] for f in result["files"]]
    assert names == ["001.jpg", "002.webp", "003.png", "audio.mp3"]
    expected = [media["jpeg"], media["webp"], media["png"], b"ID3converted"]
    if output == "zip":
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            assert archive.namelist() == names + ["metadata.json"]
            assert [archive.read(name) for name in names] == expected
            assert all(member.compress_type == zipfile.ZIP_STORED for member in archive.infolist())
            sidecar = json.loads(archive.read("metadata.json"))
        assert result["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        assert [(path / name).read_bytes() for name in names] == expected
        assert not (path / ".sift-incomplete").exists()
        assert result["sha256"] is None and result["bytes"] == sum(map(len, expected))
        sidecar = json.loads((path / "metadata.json").read_text("utf-8"))
    assert "https://example.org" not in json.dumps(sidecar)
    for item, data in zip(result["files"], expected):
        assert item["sha256"] == hashlib.sha256(data).hexdigest()
    with closing(cache.connect()) as db:
        rows = db.execute("SELECT path, sha256 FROM downloads").fetchall()
        assert len(rows) == (1 if output == "zip" else 4)
        assert all(Path(row[0]).is_absolute() for row in rows)
    another, code = execute(
        args("--photo-output", output, "--with-audio", "--duplicate", "keep", url=PHOTO_URL)
    )
    assert code == 0 and another["path"] != result["path"] and path.exists()


def test_single_photo_metadata_actual_type(photo_mocks):
    wm, _, _, _ = photo_mocks
    wm.return_value = replace(wm.return_value, photos=wm.return_value.photos[:1])
    result, status = execute(args())
    assert status == 0 and result["photo_count"] == 1
    assert Path(result["path"]).is_dir()
    assert execute(args("-f", "mp4"))[0]["error"] == "E_FORMAT"
    assert execute(args("--quality", "best"))[0]["error"] == "E_INPUT"


def test_photo_dry_run_and_mp3(photo_mocks, tmp_path):
    wm, _, cdn, _ = photo_mocks
    result, status = execute(args("--dry-run", "--with-audio", url=PHOTO_URL))
    assert status == 0 and result["photo_count"] == 3 and not cdn.called
    assert not list(tmp_path.iterdir())
    result, status = execute(args("-f", "mp3", url=PHOTO_URL))
    assert status == 0 and result["media_type"] == "photo"
    assert Path(result["path"]).read_bytes() == b"ID3converted"
    wm.return_value = replace(wm.return_value, audio_url=None)
    for flags in (("-f", "mp3"), ("--with-audio",)):
        result, status = execute(args(*flags, "--no-cache", "--provider", "tikwm", url=PHOTO_URL))
        assert status == 3 and result["error"] == "E_NO_AUDIO"


def test_photo_failure_fallback_and_limits(photo_mocks, tmp_path, monkeypatch):
    wm, io_provider, cdn, data = photo_mocks
    cdn.side_effect = [
        response(body=data["jpeg"]),
        response(body=b"<html>"),
        response(body=data["jpeg"]),
        response(body=data["webp"]),
        response(body=data["png"]),
    ]
    result, status = execute(args(url=PHOTO_URL))
    assert status == 0 and result["provider"] == "tiktokio" and io_provider.called
    original = Path(result["path"])
    monkeypatch.setenv("TKDL_MAX_PHOTOS", "2")
    result, status = execute(args("--provider", "tikwm", url=PHOTO_URL))
    assert status == 4 and result["error"] == "E_IO"
    monkeypatch.setenv("TKDL_MAX_PHOTOS", "4")
    monkeypatch.setenv("TKDL_MAX_BYTES", str(len(data["jpeg"]) + 10))
    cdn.side_effect = lambda url, *a, **kw: response(body=data[url.rsplit("/", 1)[1]])
    result, status = execute(args("--provider", "tikwm", url=PHOTO_URL))
    assert status == 4 and list((tmp_path / "out").iterdir()) == [original]


def test_album_expiry_and_incomplete(photo_mocks, tmp_path):
    wm, _, cdn, data = photo_mocks
    abandoned = tmp_path / "out/demo-123"
    abandoned.mkdir(parents=True)
    (abandoned / ".sift-incomplete").touch()
    (abandoned / "001.jpg").write_bytes(b"keep")
    cdn.side_effect = [
        response(body=data["jpeg"]),
        response(403),
        response(body=data["jpeg"]),
        response(body=data["webp"]),
        response(body=data["png"]),
    ]
    result, status = execute(args("--provider", "tikwm", url=PHOTO_URL))
    assert status == 0 and wm.call_count == 2
    assert Path(result["path"]).name == "demo-123-1"
    assert result["warnings"][0].startswith("INCOMPLETE_ALBUM")
    assert (abandoned / "001.jpg").read_bytes() == b"keep"


def test_album_history_failure(photo_mocks, monkeypatch):
    monkeypatch.setattr(cache, "record_many", Mock(side_effect=sqlite3.OperationalError("test")))
    result, status = execute(args(url=PHOTO_URL))
    assert status == 4 and result["error"] == "E_IO"
    path = Path(result["path"])
    assert (path / "001.jpg").is_file() and (path / ".sift-incomplete").is_file()
    assert not photo_mocks[1].called


@pytest.mark.parametrize("data", [b"<html>", b"0000ftypisom", image_bytes()[:50]])
def test_invalid_images(tmp_path, data):
    path = tmp_path / "photo.part"
    path.write_bytes(data)
    with pytest.raises(Error) as exc:
        photos.verify(path, 1000)
    assert exc.value.code == "E_IO"


def test_max_pixels(tmp_path):
    path = tmp_path / "photo.part"
    path.write_bytes(image_bytes())
    with pytest.raises(Error):
        photos.verify(path, 64)


@pytest.fixture
def video_mocks(monkeypatch):
    prefix = "https://example.org/"
    wm = MediaMeta(
        "123",
        "Video",
        "demo",
        1,
        None,
        [
            Variant("mp4_nowm", prefix + "1"),
            Variant("mp4_hd", prefix + "2"),
            Variant("mp4_wm", prefix + "wm"),
        ],
        None,
        "tikwm",
    )
    io_provider = replace(
        wm,
        provider="tiktokio",
        variants=[
            Variant("mp4_nowm", prefix + "1"),
            Variant("mp4_hd", prefix + "3"),
            Variant("mp4_wm", prefix + "wm2"),
        ],
    )
    first, second = Mock(return_value=wm), Mock(return_value=io_provider)
    monkeypatch.setattr(tikwm.TikWM, "fetch", first)
    monkeypatch.setattr(tiktokio.TikTokio, "fetch", second)
    cdn = Mock(
        side_effect=lambda url, *a, **kw: response(
            body=b"0000ftypisom" + url.rsplit("/", 1)[1].encode()
        )
    )
    monkeypatch.setattr(download, "request", cdn)
    monkeypatch.setattr(quality, "locate", lambda cfg: "ffprobe")
    values = {
        b"1": VideoQuality(540, 960, 30, 900000, "h264"),
        b"2": VideoQuality(720, 1280, 60, 2000000, "h264"),
        b"3": VideoQuality(1080, 1920, 30, 3000000, "hevc"),
        b"wm": VideoQuality(720, 1280, 30, 2000000, "h264"),
        b"wm2": VideoQuality(1080, 1920, 30, 3000000, "h264"),
    }
    monkeypatch.setattr(
        quality, "probe", lambda binary, path, timeout: values[path.read_bytes()[12:]]
    )
    return first, second, cdn, values


@pytest.mark.parametrize(
    "mode,provider,variant,count",
    [("standard", "tikwm", "1", 1), ("hd", "tikwm", "2", 2), ("best", "tiktokio", "3", 3)],
)
def test_quality_modes(video_mocks, mode, provider, variant, count):
    _, _, cdn, _ = video_mocks
    result, status = execute(args("--quality", mode))
    assert status == 0, result
    assert result["quality_status"] == "verified" and result["provider"] == provider
    assert Path(result["path"]).read_bytes() == b"0000ftypisom" + variant.encode()
    assert result["candidates_checked"] == count == cdn.call_count
    assert result["sha256"] == hashlib.sha256(Path(result["path"]).read_bytes()).hexdigest()


def test_quality_partial_forced_filter(video_mocks):
    _, second, cdn, _ = video_mocks
    second.side_effect = ProviderError("E_PROVIDER", "offline")
    result, status = execute(args("--quality", "best"))
    assert status == 0 and result["quality_status"] == "partial"
    assert result["warnings"][0].startswith("BEST_PARTIAL")
    second.reset_mock()
    cdn.reset_mock()
    result, status = execute(args("--quality", "best", "--wm", "--provider", "tikwm"))
    assert status == 0 and result["variant"] == "mp4_wm"
    assert result["quality_status"] == "verified" and result["candidates_checked"] == 1
    assert not second.called and cdn.call_count == 1


def test_quality_hd_fallback_and_missing_probe(video_mocks, monkeypatch):
    _, _, _, values = video_mocks
    for key in values:
        values[key] = VideoQuality(360, 640, 30, 100000, "h264")
    result, status = execute(args("--hd"))
    assert status == 0 and result["warnings"][0].startswith("HD_UNAVAILABLE")
    assert result["quality_status"] == "verified"
    monkeypatch.setattr(quality, "locate", lambda _: None)
    result, status = execute(args("--hd"))
    assert status == 0 and result["quality_status"] == "unverified"
    assert result["warnings"][0].startswith("QUALITY_UNVERIFIED")
    result, status = execute(args("--quality", "best"))
    assert status == 5 and result["error"] == "E_FFMPEG"
    result, status = execute(args("--quality", "best", "--dry-run"))
    assert status == 0 and result["quality_status"] == "pending"
    assert len(result["candidates"]) == 3 and "https://example.org" not in json.dumps(result)


def test_quality_failed_candidate_and_score(video_mocks):
    _, _, cdn, values = video_mocks
    values[b"3"] = VideoQuality(720, 1280, 120, 1900000, "h264")
    result, status = execute(args("--quality", "best"))
    assert status == 0 and result["provider"] == "tikwm"  # Video bitrate precedes FPS.
    cdn.side_effect = [
        response(403),
        response(403),
        response(body=b"0000ftypisom1"),
        response(body=b"0000ftypisom3"),
    ]
    result, status = execute(args("--quality", "best"))
    assert (
        status == 0 and result["quality_status"] == "partial" and result["provider"] == "tiktokio"
    )
    assert quality.score(values[b"2"], 0, 0) > quality.score(values[b"3"], 1, 1)
    assert quality.score(VideoQuality(720, 1280, 60, 10, "h264"), 1, 1) > quality.score(
        VideoQuality(720, 1280, 30, 10, "h264"), 0, 0
    )


def test_ffprobe_parser(monkeypatch, tmp_path):
    import subprocess

    raw = {
        "streams": [
            {
                "width": 720,
                "height": 1280,
                "avg_frame_rate": "0/0",
                "r_frame_rate": "30000/1001",
                "bit_rate": "N/A",
                "codec_name": "h264",
            }
        ]
    }
    call = Mock(return_value=Mock(stdout=json.dumps(raw).encode()))
    monkeypatch.setattr(subprocess, "run", call)
    result = quality.probe("ffprobe", tmp_path / "test.mp4", 15)
    assert result.fps == pytest.approx(29.97, abs=0.01) and result.bitrate_bps is None
    assert call.call_args.kwargs["timeout"] == 15
    raw["streams"][0]["width"] = 0
    call.return_value.stdout = json.dumps(raw).encode()
    with pytest.raises(Error):
        quality.probe("ffprobe", tmp_path / "test.mp4", 15)


def test_cache_migration(tmp_path, fixture):
    db_path = tmp_path / ".cache/tkdl/sift.sqlite3"
    db_path.parent.mkdir(parents=True)
    meta = tikwm.parse(json.loads(fixture("tikwm_success.json")))
    from dataclasses import asdict

    payload = asdict(meta)
    payload.pop("media_type")
    payload.pop("photos")
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE videos(video_id TEXT PRIMARY KEY, provider TEXT NOT NULL, meta_json TEXT NOT NULL, fetched_at INTEGER NOT NULL)"
        )
        db.execute(
            "INSERT INTO videos VALUES(?,?,?,unixepoch())", ("123", "tikwm", json.dumps(payload))
        )
        db.execute(
            "CREATE TABLE downloads(video_id TEXT NOT NULL,path TEXT NOT NULL,sha256 TEXT,bytes INTEGER,at INTEGER NOT NULL)"
        )
        db.execute("INSERT INTO downloads VALUES('123','old','hash',4,0)")
    with closing(cache.connect(dry=True)) as db:
        assert cache.get(db, "123", 6, "tikwm").media_type == "video"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
    with closing(cache.connect()) as db:
        assert cache.get(db, "123", 6, "tikwm").photos == []
        cache.put(db, replace(meta, provider="tiktokio"))
        assert cache.get(db, "123", 6, "tiktokio")
        cache.discard(db, "123", "tikwm")
    with closing(cache.connect()) as db:
        assert cache.get(db, "123", 6, "tikwm") is None
        assert cache.get(db, "123", 6, "tiktokio")
        assert db.execute("SELECT path FROM downloads").fetchone()[0] == "old"
        assert db.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 1


def test_media_redirect_rejects_local(monkeypatch):
    import socket

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    redirect = Mock(is_redirect=True, headers={"Location": "http://127.0.0.1/admin"})
    redirect.__enter__ = Mock(return_value=redirect)
    redirect.__exit__ = Mock()
    request = Mock(return_value=redirect)
    monkeypatch.setattr(http, "request", request)
    with pytest.raises(ProviderError):
        with http.media_request("https://example.org/picture", 60):
            pytest.fail("Redirect to local address was allowed")
    assert request.call_count == 1
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(ProviderError):
        http.validate_media_target("https://example.org/picture")


def test_media_response_progress_timeout(monkeypatch):
    response = Mock(status_code=200, headers={}, raw=Mock())
    response.raw.read1.side_effect = [b"a", b"b", b""]
    clock = Mock(side_effect=[0, 1, 5])
    monkeypatch.setattr(http.time, "monotonic", clock)
    chunks = http.MediaResponse(response, timeout=3).iter_content(128 * 1024)
    assert next(chunks) == b"a"
    with pytest.raises(ProviderError) as exc:
        next(chunks)
    assert exc.value.code == "E_IO"


def test_media_adapter_pins_address_and_tls():
    import requests

    adapter = http.MediaAdapter("example.org", ("93.184.216.34",))
    prepared = requests.Request("GET", "https://example.org/photo").prepare()
    try:
        pool = adapter.get_connection_with_tls_context(prepared, verify=True)
        assert pool.host == "93.184.216.34"
        assert pool.assert_hostname == "example.org"
        assert pool.conn_kw["server_hostname"] == "example.org"
    finally:
        adapter.close()


def test_auto_conditional_album_options(photo_mocks):
    options = args("--quality", "best", "--wm", "--photo-output", "zip", "--with-audio")
    options.conditional_options = True
    result, status = execute(options)
    assert status == 0 and result["format"] == "photo"
    assert result["photo_output"] == "zip" and result["audio_included"]


def test_auto_conditional_video_options(video_mocks):
    options = args("--quality", "best", "--photo-output", "zip", "--with-audio")
    options.conditional_options = True
    result, status = execute(options)
    assert status == 0 and result["format"] == "mp4"
    assert result["quality_requested"] == "best"


def test_auto_preserves_options_for_next_operation(photo_mocks):
    options = args(url=PHOTO_URL)
    for _ in range(2):
        result, status = execute(options)
        assert status == 0 and result["format"] == "photo"
    assert options.format == "auto" and options.quality is None and options.photo_output is None


def test_best_suspended_and_no_cache(video_mocks):
    from tkdl.breaker import Breaker

    with closing(cache.connect()) as db:
        for _ in range(3):
            Breaker(db).finish("tikwm", "E_PROVIDER")
    result, status = execute(args("--quality", "best", "--no-cache"))
    assert status == 0 and result["quality_status"] == "partial"
    assert result["provider"] == "tiktokio" and result["providers_checked"] == ["tikwm", "tiktokio"]
    assert not video_mocks[0].called
    with closing(cache.connect()) as db:
        assert cache.get(db, "123", 6, "tiktokio") is None
        assert db.execute("SELECT COUNT(*) FROM downloads").fetchone()[0] == 1


def test_probe_synthetic_mp4(tmp_path):
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("Synthetic media requires FFmpeg and ffprobe on PATH.")
    measurements = []
    for width, height, fps in ((180, 320, 24), (720, 1280, 30)):
        path = tmp_path / f"{width}.mp4"
        subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c=blue:s={width}x{height}:r={fps}",
                "-t",
                "0.25",
                "-c:v",
                "mpeg4",
                "-b:v",
                "300k",
                str(path),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        measured = quality.probe(ffprobe, path, 15)
        assert (measured.width, measured.height, measured.fps) == (width, height, fps)
        measurements.append(measured)
    assert quality.score(measurements[1], 0, 0) > quality.score(measurements[0], 0, 0)


def test_transfer_loopback(monkeypatch, tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    import requests

    from tkdl.config import Config
    from tkdl.output import Progress

    media = b"0000ftypisom"

    class LocalMedia(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header(
                "Content-Length", str(len(media) + (5 if self.path == "/short" else 0))
            )
            self.end_headers()
            self.wfile.write(media)

    with ThreadingHTTPServer(("127.0.0.1", 0), LocalMedia) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            # Only the test server bypasses HTTPS target validation.
            monkeypatch.setattr(download, "request", http.request)
            with requests.Session() as client:
                client.trust_env = False
                monkeypatch.setattr(requests, "request", client.request)
                base = f"http://127.0.0.1:{server.server_port}"
                path = tmp_path / "candidate.part"
                download.transfer(base + "/valid", path, Config(), Progress(True))
                assert path.read_bytes() == media
                for endpoint, cfg in (("/short", Config()), ("/valid", Config(max_bytes=4))):
                    with pytest.raises(Error) as exc:
                        download.transfer(base + endpoint, path, cfg, Progress(True))
                    assert exc.value.code == "E_IO"
        finally:
            server.shutdown()
            worker.join()
