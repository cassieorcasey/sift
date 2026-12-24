import json
import math
import shutil
import subprocess
from fractions import Fraction
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from .models import Error, VideoQuality


def locate(cfg):
    binary = shutil.which(cfg.ffprobe_path)
    if not binary and cfg.ffprobe_path == "ffprobe":
        ffmpeg = shutil.which(cfg.ffmpeg_path)
        if ffmpeg:
            binary = shutil.which(str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)))
        if not binary:
            try:
                package = distribution("ffmpeg-binaries")
                binary = shutil.which(str(package.locate_file("ffmpeg/binaries/bin/ffprobe")))
            except PackageNotFoundError:
                pass
    return binary


def positive_int(value):
    try:
        number = int(str(value))
        return number if number > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def frame_rate(value):
    try:
        number = float(Fraction(value))
        return number if math.isfinite(number) and number > 0 else None
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None


def probe(binary, path, timeout):
    try:
        result = subprocess.run(
            [
                binary,
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-select_streams",
                "V:0",
                "-show_entries",
                "stream=width,height,avg_frame_rate,r_frame_rate,bit_rate,codec_name",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            timeout=timeout,
        )
        for stream in json.loads(result.stdout)["streams"]:
            width = positive_int(stream.get("width"))
            height = positive_int(stream.get("height"))
            if width and height:
                return VideoQuality(
                    width,
                    height,
                    frame_rate(stream.get("avg_frame_rate"))
                    or frame_rate(stream.get("r_frame_rate")),
                    positive_int(stream.get("bit_rate")),
                    stream["codec_name"] if isinstance(stream.get("codec_name"), str) else None,
                )
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass
    raise Error("E_QUALITY", "FFprobe tidak dapat memverifikasi stream video.")


def score(quality, provider_priority, variant_order):
    return (
        quality.width * quality.height,
        min(quality.width, quality.height),
        quality.bitrate_bps or 0,
        quality.fps or 0.0,
        -provider_priority,
        -variant_order,
    )
