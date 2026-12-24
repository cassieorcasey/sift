"""Bounded, read-only FFprobe inspection for Source Fidelity."""

import hashlib
import json
import math
import re
import subprocess
import threading
from collections import Counter
from fractions import Fraction

from .models import Error
from .quality import positive_int


def invalid():
    return Error("E_QUALITY", "Kontainer atau stream MP4 tidak lengkap atau gagal didekode.")


def number(x):
    try:
        n = float(str(x))
        return n if math.isfinite(n) else None
    except ValueError:
        return None


def ratio(x):
    try:
        s = str(x).replace(":", "/")
        if not re.fullmatch(r"\d{1,18}(/\d{1,18})?", s):
            return None
        f = Fraction(s)
        return f if f > 0 else None
    except ZeroDivisionError:
        return None


def exact(f):
    return f"{f.numerator}/{f.denominator}" if f is not None else None


def label(x):
    return x[:96] if isinstance(x, str) and x not in ("", "unknown", "N/A") else None


def run_probe(binary, path, options, timeout, consume):
    cmd = [
        binary,
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        *options,
        str(path.absolute()),
    ]
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except OSError as e:
        raise Error("E_FFMPEG", "FFprobe tidak dapat dijalankan.") from e
    errors = bytearray()

    def drain():
        while chunk := proc.stderr.read(4096):
            errors.extend(chunk[: 4096 - len(errors)])

    stopped = threading.Event()

    def stop():
        stopped.set()
        proc.kill()

    timer = threading.Timer(timeout, stop)
    reader = threading.Thread(target=drain)
    with proc:
        reader.start()
        timer.start()
        try:
            if not consume(proc.stdout):
                stop()
            proc.wait()
        finally:
            timer.cancel()
            timer.join()
            if proc.poll() is None:
                proc.kill()
            reader.join()
    if errors or (proc.returncode and not stopped.is_set()):
        raise invalid()
    return not stopped.is_set()


class Timeline:
    def __init__(self, base):
        self.base = base
        self.count = self.bad = 0
        self.first = self.last = self.duration = None
        self.hist = Counter()
        self.overflow = False
        self.digest = hashlib.sha256(b"sift-timeline-v1\n")

    def push(self, row):
        self.count += 1
        self.duration = positive_int(row.get("duration")) or positive_int(row.get("pkt_duration"))
        try:
            pts = int(row.get("best_effort_timestamp", ""))
        except (ValueError, TypeError):
            self.bad += 1
            return
        if self.first is None:
            self.first = pts
        if self.last is not None:
            delta = pts - self.last
            if delta <= 0:
                self.bad += 1
            elif delta in self.hist or len(self.hist) < 4096:
                self.hist[delta] += 1
            else:
                self.overflow = True
        self.last = pts
        if self.base:
            self.digest.update((exact((pts - self.first) * self.base) + "\n").encode())

    def finish(self, complete):
        span = fps = timeline = None
        cadence = "unknown"
        intervals = None
        if self.base and self.first is not None:
            span = (self.last - self.first) * self.base
            if not self.bad and complete:
                if span > 0:
                    fps = (self.count - 1) / span
                if self.duration:
                    self.digest.update(("last=" + exact(self.duration * self.base) + "\n").encode())
                timeline = self.digest.hexdigest()
            if self.hist and not self.overflow:
                total = sum(self.hist.values())

                def at(i):
                    for step, count in sorted(self.hist.items()):
                        if i < count:
                            return step
                        i -= count

                median = Fraction(at((total - 1) // 2) + at(total // 2), 2)
                lo, hi = min(self.hist), max(self.hist)
                intervals = {
                    k: float(v * self.base * 1000)
                    for k, v in (("min", lo), ("median", median), ("max", hi))
                }
                if total >= 3 and not self.bad and complete:
                    cadence = "cfr" if hi - lo <= max(1, median / 200) else "vfr"
        return dict(
            frames_read=self.count,
            first_pts=self.first,
            last_pts=self.last,
            timestamp_span_s=exact(span),
            observed_fps=float(fps) if fps else None,
            observed_fps_ratio=exact(fps),
            cadence=cadence,
            frame_interval_ms=intervals,
            timestamp_anomalies=self.bad,
            timeline_sha256=timeline,
            scan_status="complete" if complete and cadence != "unknown" else "limited",
        )


def common(s):
    return dict(
        stream_index=s["index"],
        codec=label(s.get("codec_name")),
        profile=label(s.get("profile")),
        bitrate_bps=positive_int(s.get("bit_rate")),
        bit_depth=positive_int(s.get("bits_per_raw_sample"))
        or positive_int(s.get("bits_per_sample")),
        duration_s=number(s.get("duration")),
        start_time_s=number(s.get("start_time")),
        declared_frames=positive_int(s.get("nb_frames")),
    )


def visual(s):
    v = common(s)
    w, h = (positive_int(s.get(k)) for k in ("width", "height"))
    if not w or not h or max(w, h) > 131072:
        raise invalid()
    rotation = number(s.get("tags", {}).get("rotate"))
    for item in s.get("side_data_list", []):
        if "rotation" in item:
            rotation = number(item["rotation"])
    sar = ratio(s.get("sample_aspect_ratio"))
    dar = ratio(s.get("display_aspect_ratio"))
    dw, dh = round(h * dar if dar else w * (sar or 1)), h
    if rotation is not None and rotation % 180 == 90:
        dw, dh = dh, dw
    for k in ("pix_fmt", "color_range", "color_space", "color_primaries", "color_transfer"):
        v[k] = label(s.get(k))
    pix = v["pix_fmt"] or ""
    depth = re.search(r"p(9|10|12|14|16)(?:le|be)$", pix)
    if not v["bit_depth"]:
        if depth:
            v["bit_depth"] = int(depth[1])
        elif pix in ("yuv420p", "yuv422p", "yuv444p", "nv12", "rgb24", "yuvj420p"):
            v["bit_depth"] = 8
    return v | dict(
        width=w,
        height=h,
        display_width=dw,
        display_height=dh,
        rotation=rotation,
        level=positive_int(s.get("level")),
        sample_aspect_ratio=exact(sar),
        display_aspect_ratio=exact(dar),
        hdr_signaling={"smpte2084": "PQ", "arib-std-b67": "HLG"}.get(
            v["color_transfer"], "unknown"
        ),
        **{k: exact(ratio(s.get(k))) for k in ("time_base", "avg_frame_rate", "r_frame_rate")},
    )


def inspect(binary, path, cfg):
    buf = bytearray()

    def metadata(pipe):
        buf.extend(pipe.read(2_097_153))
        return len(buf) <= 2_097_152

    if not run_probe(
        binary, path, ["-show_format", "-show_streams", "-of", "json"], cfg.probe_timeout, metadata
    ):
        raise invalid()
    try:
        data = json.loads(buf)
        streams = data["streams"]
        fmt = data["format"]
        if (
            "mp4" not in fmt["format_name"].split(",")
            or positive_int(fmt["size"]) != path.stat().st_size
        ):
            raise invalid()
        if (
            not isinstance(streams, list)
            or len(streams) > 256
            or any(type(s["index"]) is not int for s in streams)
        ):
            raise invalid()
        primary = next(
            s
            for s in streams
            if s["codec_type"] == "video"
            and not any(
                s.get("disposition", {}).get(k)
                for k in ("attached_pic", "timed_thumbnails", "still_image")
            )
        )
        v = visual(primary)
        audio = {
            s["index"]: common(s)
            | dict(
                sample_rate_hz=positive_int(s.get("sample_rate")),
                channels=positive_int(s.get("channels")),
                channel_layout=label(s.get("channel_layout")),
                decoded_frames=0,
                sample_count=None,
            )
            for s in streams
            if s["codec_type"] == "audio"
        }
        inventory = [
            dict(index=s["index"], type=label(s["codec_type"]), codec=label(s.get("codec_name")))
            for s in streams
        ]
    except (
        StopIteration,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
    ) as e:
        raise invalid() from e
    clock = Timeline(ratio(v["time_base"]))

    def frames(pipe):
        count = 0
        while line := pipe.readline(65537):
            if len(line) > 65536:
                return False
            if not line.startswith(b"frame|"):
                continue
            count += 1
            if count > cfg.fidelity_max_frames:
                return False
            row = dict(
                x.split("=", 1)
                for x in line.decode("utf8", "replace").strip().split("|")
                if "=" in x
            )
            try:
                index = int(row["stream_index"])
            except (KeyError, ValueError):
                raise invalid() from None
            if index == v["stream_index"] and row.get("media_type") == "video":
                clock.push(row)
            elif index in audio and row.get("media_type") == "audio":
                a = audio[index]
                a["decoded_frames"] += 1
                if samples := positive_int(row.get("nb_samples")):
                    a["sample_count"] = (a["sample_count"] or 0) + samples
        return True

    complete = run_probe(
        binary,
        path,
        [
            "-show_frames",
            "-show_entries",
            "frame=media_type,stream_index,best_effort_timestamp,duration,pkt_duration,nb_samples",
            "-of",
            "compact=p=1:nk=0",
        ],
        cfg.fidelity_scan_timeout,
        frames,
    )
    if complete and (not clock.count or any(not a["decoded_frames"] for a in audio.values())):
        raise invalid()
    if complete and v["declared_frames"] and clock.count < v["declared_frames"]:
        raise invalid()
    timing = clock.finish(complete)
    warnings = []
    if not complete:
        warnings.append("SCAN_LIMIT")
    if timing["cadence"] == "unknown":
        warnings.append("TIMING_UNVERIFIED")
    if not audio:
        warnings.append("AUDIO_MISSING")
    for a in audio.values():
        if complete and a["duration_s"] and a["sample_rate_hz"] and a["sample_count"]:
            if a["duration_s"] - a["sample_count"] / a["sample_rate_hz"] > max(
                0.1, a["duration_s"] * 0.02
            ):
                raise invalid()
    if v["avg_frame_rate"] is None or v["pix_fmt"] is None:
        warnings.append("METADATA_INCOMPLETE")
    v.update(timing, timing=timing)
    return dict(
        scan_completed=complete,
        video=v,
        audio_streams=list(audio.values()),
        warnings=warnings,
        audio_status=("verified" if complete else "limited") if audio else "none",
        container=dict(
            format=label(fmt["format_name"]),
            duration_s=number(fmt.get("duration")),
            bitrate_bps=positive_int(fmt.get("bit_rate")),
            bytes=path.stat().st_size,
            streams=inventory,
            video_count=sum(s["type"] == "video" for s in inventory),
            audio_count=len(audio),
        ),
    )
