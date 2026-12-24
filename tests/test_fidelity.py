import hashlib
import json
import shutil
import subprocess
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_download import URL, response
from test_update import args

from tkdl import download, fidelity, inspection, quality
from tkdl.cli import execute, parser
from tkdl.config import Config
from tkdl.models import Error, MediaMeta, Variant
from tkdl.web import media_options


@pytest.mark.parametrize("rate", ["24", "25", "30", "50", "60", "30000/1001", "60000/1001"])
def test_exact_rate(rate):
    t = inspection.Timeline(1 / Fraction(rate))
    for i in range(-2, 8):
        t.push({"best_effort_timestamp": i, "duration": 1})
    r = t.finish(True)
    assert r["cadence"] == "cfr" and Fraction(r["observed_fps_ratio"]) == Fraction(rate)


@pytest.mark.parametrize(
    "ticks,kind",
    [
        ([0, 10, 21, 31], "cfr"),
        ([0, 10, 25, 35], "vfr"),
        ([0, 0, 10, 20], "unknown"),
        ([0, None, 1, 2], "unknown"),
        ([0, 1], "unknown"),
    ],
)
def test_clock(ticks, kind):
    t = inspection.Timeline(Fraction(1, 1000))
    for i in ticks:
        t.push(dict(best_effort_timestamp=i))
    assert t.finish(True)["cadence"] == kind


@pytest.mark.parametrize(
    "flags",
    [
        "--quality source --hd",
        "--reference test",
        "--require-original",
        "--quality source -f photo",
        "--quality source -f mp3",
        "--quality source --require-original",
    ],
)
def test_invalid(flags):
    assert execute(args(*flags.split()))[1] == 2


def test_web_policy():
    data = dict(url=URL, format="auto", quality="source")
    default = parser().parse_args(["--web"])
    assert media_options(data, default).quality == "source"
    with pytest.raises(ValueError):
        media_options(data | dict(reference="private.mp4"), default)


def test_visual():
    v = inspection.visual(
        dict(
            index=2,
            width=1920,
            height=1080,
            side_data_list=[{"rotation": 90}],
            pix_fmt="yuv420p10le",
            color_transfer="smpte2084",
            time_base="1/0",
        )
    )
    assert (
        v["display_width"] == 1080
        and v["bit_depth"] == 10
        and v["hdr_signaling"] == "PQ"
        and v["time_base"] is None
    )


@pytest.fixture
def provider(monkeypatch):
    media = MediaMeta(
        "123",
        "Demo",
        "demo",
        1,
        None,
        [Variant("mp4_hd", "a"), Variant("mp4_nowm", "b")],
        None,
        "tikwm",
    )
    monkeypatch.setattr(
        download.providers, "fetch_one", lambda *a, **kw: replace(media, provider=a[-1])
    )
    cdn = Mock()
    monkeypatch.setattr(download, "request", cdn)
    return cdn


def source(*flags):
    return execute(args("--quality", "source", *flags))


def test_pending(provider, monkeypatch):
    monkeypatch.setattr(quality, "locate", lambda cfg: None)
    for flag in ["--preview", "--dry-run"]:
        result, status = source(flag)
        assert (
            status == 0
            and result["integrity_status"] == "pending"
            and result["original_status"] == "not_checked"
        )
    assert source()[1] == 5 and not provider.called


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        pytest.skip("Requires ffmpeg and ffprobe")
    root = tmp_path_factory.mktemp("video")

    def make(name, rate, audio=False, vfr=False):
        out = root / (name + ".mp4")
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=160x90:r={rate}:d=1"]
        if audio:
            cmd += [
                "-f",
                "lavfi",
                "-i",
                "sine=duration=1:sample_rate=48000",
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-map",
                "1:a",
                "-ac",
                "2",
            ]
        if vfr:
            cmd += ["-vf", "select='not(eq(mod(n,4),0))'", "-fps_mode", "vfr"]
        subprocess.run([*cmd, "-c:v", "libx264", str(out)], check=True)
        return out

    return (
        make("slow", 30),
        make("fast", "60000/1001"),
        make("sound", 30, True),
        make("variable", 30, vfr=True),
    )


def test_inspect(files):
    slow, fast, sound, variable = files

    def probe(path, **kw):
        return inspection.inspect("ffprobe", path, Config(**kw))

    assert probe(variable)["video"]["cadence"] == "vfr"
    assert probe(slow)["audio_status"] == "none"
    profiles = probe(sound)["audio_streams"]
    assert len(profiles) == 2 and all(
        a["channels"] == 2 and a["sample_rate_hz"] == 48000 for a in profiles
    )
    assert probe(fast, fidelity_max_frames=4)["video"]["scan_status"] == "limited"
    with pytest.raises(Error):
        probe(Path(__file__))


def test_select(files, provider, monkeypatch):
    slow, fast, sound, _ = files
    provider.side_effect = lambda url, *a, **k: response(
        body=(slow if url == "a" else fast).read_bytes()
    )
    result, status = source("--save-meta")
    assert status == 0 and result["fidelity"]["video"]["observed_fps_ratio"] == "60000/1001"
    output = Path(result["path"])
    assert output.read_bytes() == fast.read_bytes()
    assert (
        json.loads(output.with_suffix(".json").read_text())["integrity_status"] == "source_verified"
    )
    assert provider.call_count == 2
    again, status = source("--save-meta")
    assert status == 0 and again["download_status"] == "reused" and provider.call_count == 4
    keep, status = source("--duplicate", "keep")
    assert keep["path"] != str(output)
    ref = ["--reference", str(slow), "--require-original"]
    match, status = source(*ref)
    assert status == 0 and match["original_status"] == "original_matched"
    assert match["sha256"] == hashlib.sha256(slow.read_bytes()).hexdigest()
    assert str(slow) not in str(match)
    count = provider.call_count
    reuse, status = source(*ref, "--duplicate", "reuse")
    assert reuse["warnings"][-1].startswith("SOURCE_REUSED") and count == provider.call_count
    Path(match["path"]).write_bytes(b"broken")
    detail, status = execute(
        parser().parse_args(["--history", "--history-id", str(match["history_id"]), "--verify"])
    )
    assert detail["entry"]["result"]["integrity_status"] == "failed"
    assert detail["entry"]["result"]["original_status"] != "original_matched"
    assert (
        source("--reference", str(sound), "--require-original")[0]["error"]
        == "E_ORIGINAL_UNAVAILABLE"
    )
    mismatch, status = source("--reference", str(sound))
    assert mismatch["original_status"] == "original_mismatch" and mismatch["quality"]["fps"] == 30
    assert source("--reference", "https://example.org/x")[0]["error"] == "E_REFERENCE"
    provider.side_effect = lambda url, *a, **k: response(
        body=sound.read_bytes() if url == "a" else fast.read_bytes()[:200]
    )
    r, status = source("--provider", "tikwm")
    assert status == 0 and r["quality_status"] == "partial"
    assert r["fidelity"]["candidates"][-1]["status"] == "excluded"
    monkeypatch.setattr(download, "publish", lambda part, path: path.write_bytes(b"wrong"))
    bad, status = source("--duplicate", "keep")
    assert status == 4 and bad["error"] == "E_INTEGRITY" and Path(bad["path"]).exists()


def test_timeout(tmp_path):
    import sys
    import time

    script = tmp_path / "delay.py"
    script.write_text("import time;time.sleep(10)")
    start = time.monotonic()
    from unittest.mock import patch

    popen = subprocess.Popen
    with patch.object(
        inspection.subprocess, "Popen", lambda cmd, **kw: popen([sys.executable, str(script)], **kw)
    ):
        assert not inspection.run_probe("probe", script, [], 0.2, lambda pipe: pipe.read() == b"")
    assert time.monotonic() - start < 5


def test_ranking_and_dedup(provider, files, monkeypatch):
    from copy import deepcopy

    slow, fast, _, _ = files
    first = inspection.inspect("ffprobe", slow, Config())
    other = deepcopy(first)
    a, b = first["video"], other["video"]
    a.update(width=1920, height=1080, bitrate_bps=1)
    b.update(width=1280, height=720, observed_fps=60, observed_fps_ratio="60/1", bitrate_bps=900000)
    probe = Mock(side_effect=[first, other])
    monkeypatch.setattr(fidelity, "inspect", probe)
    provider.side_effect = lambda url, *args, **kw: response(
        body=(slow if url == "a" else fast).read_bytes()
    )
    r, status = source()
    assert not status and "RESOLUTION_FPS_TRADEOFF" in r["warnings"]
    b.update(width=1920, height=1080, observed_fps=30, observed_fps_ratio="30/1", codec="hevc")
    probe.side_effect = [first, other]
    assert source()[0]["variant"] == "mp4_hd"
    b["codec"] = a["codec"]
    probe.side_effect = [first, other]
    assert source()[0]["variant"] == "mp4_nowm"
    b.update(bitrate_bps=1, observed_fps=60, observed_fps_ratio="60/1")
    a["bitrate_bps"] = 900000
    probe.side_effect = [first, other]
    assert source()[0]["quality"]["fps"] == 60
    provider.side_effect = lambda *a, **k: response(body=slow.read_bytes())
    probe.side_effect = [first]
    assert source()[1] == 0


def test_limited_and_expired(provider, files, monkeypatch):
    monkeypatch.setenv("TKDL_FIDELITY_MAX_FRAMES", "5")
    r = response(body=files[0].read_bytes())
    provider.side_effect = [response(403), r, r]
    result, status = source("--provider", "tikwm")
    assert not status and result["quality_status"] == "partial"
    assert result["fidelity_scan_status"] == "limited"
    assert result["integrity_status"] == "source_verified"
    assert result["providers_checked"] == ["tikwm"]
    assert not list(Path(result["path"]).parent.glob(".tkdl-*"))


def test_reference_changes(provider, files, monkeypatch, tmp_path):
    ref = tmp_path / "local.mp4"
    ref.write_bytes(files[0].read_bytes())

    def change(*args):
        ref.write_bytes(b"changed")
        return {}

    monkeypatch.setattr(fidelity, "inspect", change)
    assert source("--reference", str(ref))[0]["error"] == "E_REFERENCE"
    assert not provider.called


def test_validation_of_limits(monkeypatch):
    monkeypatch.setenv("TKDL_FIDELITY_MAX_FRAMES", "0")
    assert source()[1] == 2
