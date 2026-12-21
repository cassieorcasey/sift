import json
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from tkdl import cache, download
from tkdl.cli import main
from tkdl.models import ProviderError
from tkdl.providers import tiktokio, tikwm

URL = "https://www.tiktok.com/@demo/video/123"
VIDEO = b"0000ftypisom"


def response(status=200, body=VIDEO, length=None):
    r = MagicMock(status_code=status, headers={"Content-Length": str(length or len(body))})
    r.__enter__.return_value = r
    r.iter_content.return_value = [body]
    return r


@pytest.fixture
def mocks(fixture, monkeypatch):
    wm = Mock(return_value=tikwm.parse(json.loads(fixture("tikwm_success.json"))))
    io = Mock(return_value=tiktokio.parse(fixture("tiktokio_success.html"), URL))
    cdn = Mock(return_value=response())
    monkeypatch.setattr(tikwm.TikWM, "fetch", wm)
    monkeypatch.setattr(tiktokio.TikTokio, "fetch", io)
    monkeypatch.setattr(download, "request", cdn)
    return wm, io, cdn


def test_dry_run(mocks, tmp_path, capsys):
    assert main([URL, "--json", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["video_id"] == "123"
    assert not list(tmp_path.iterdir()) and not mocks[2].called


def test_success(mocks, tmp_path, capsys):
    wm, io, cdn = mocks
    for _ in range(2):
        assert main([URL, "--save-meta", "--json", "--duplicate", "keep"]) == 0
        out = capsys.readouterr()
        assert "MB" in out.err
        path = Path(json.loads(out.out)["path"])
        assert path.read_bytes() == VIDEO
        assert json.loads(path.with_suffix(".json").read_text("utf8"))["id"] == "123"
    assert path.name == "demo-123-1.mp4" and wm.call_count == 1
    with closing(cache.connect()) as db:
        assert db.execute("SELECT count(*) FROM downloads").fetchone()[0] == 2
        assert cache.get(db, "123", 0) is None
    assert main([URL, "--no-cache", "--title"]) == 0
    assert wm.call_count == 2 and (tmp_path / "out/Hello_world.mp4").exists()


def test_fallback(mocks, capsys):
    wm, io, cdn = mocks
    wm.side_effect = ProviderError("E_PROVIDER", "error")
    assert main([URL, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["provider"] == "tiktokio"
    io.side_effect = wm.side_effect
    for _ in range(3):
        assert main([URL, "--no-cache"]) == 3
    assert main([URL, "--no-cache", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["error"] == "E_PROVIDERS_DOWN"
    assert wm.call_count == 3
    assert main([URL, "--no-cache", "--provider", "tikwm"]) == 3
    assert wm.call_count == 4


@pytest.mark.parametrize("status", [403, 404])
def test_expiry(mocks, status):
    wm, _, cdn = mocks
    assert main([URL]) == 0
    cdn.side_effect = [response(status), response()]
    assert main([URL]) == 0 and wm.call_count == 2
    cdn.side_effect = [response(status), response(status)]
    assert main([URL]) == 3 and wm.call_count == 3
    with closing(cache.connect()) as db:
        assert not cache.get(db, "123", 6)


def test_integrity(mocks, tmp_path, monkeypatch):
    cdn = mocks[2]
    cdn.return_value = response(length=99)
    assert main([URL]) == 4
    cdn.return_value = response(body=b"<html>")
    assert main([URL]) == 4
    monkeypatch.setenv("TKDL_MAX_BYTES", "4")
    cdn.return_value = response()
    cdn.return_value.headers = {}
    assert main([URL]) == 4
    assert not list((tmp_path / "out").iterdir())


def test_errors(monkeypatch, capsys):
    assert main(["--json", "--format", "xyz"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "E_INPUT"
    monkeypatch.setenv("TKDL_FFMPEG_PATH", "missing-ffmpeg-binary")
    assert main([URL, "-f", "mp3"]) == 5


def test_mp3_fallback(mocks, tmp_path, monkeypatch):
    from dataclasses import replace

    wm, _, cdn = mocks
    wm.return_value = replace(wm.return_value, audio_url=None)
    monkeypatch.setattr(download.ffmpeg, "locate", lambda _: "ffmpeg")
    monkeypatch.setattr(download.ffmpeg, "convert", lambda _, src, dst: dst.write_bytes(b"ID3"))
    assert main([URL, "-f", "mp3"]) == 0
    assert cdn.call_args.args[0].endswith("/video")
    assert list((tmp_path / "out").iterdir()) == [tmp_path / "out/demo-123.mp3"]
