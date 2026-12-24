"""Read-only frame and stream timestamp audit."""

import hashlib
import re
import subprocess
import threading
from fractions import Fraction

from .models import Error


def fraction(value):
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError):
        return None


def sync_summary(video, audio, complete):
    streams = []
    vs, ve = fraction(video.get("start_s")), fraction(video.get("end_s"))
    for a in audio:
        start, end = fraction(a.get("start_s")), fraction(a.get("end_s"))
        first = (start - vs) * 1000 if start is not None and vs is not None else None
        last = (end - ve) * 1000 if end is not None and ve is not None else None
        delta = last - first if first is not None and last is not None else None
        known = [abs(x) for x in (first, last, delta) if x is not None]
        maximum = max(known, default=0)
        partial = (
            not complete
            or len(known) != 3
            or bool(a["missing_timestamp_count"])
            or bool(video["timestamp_anomalies"])
        )
        status = (
            "large_offset"
            if maximum >= 250
            else "offset_detected"
            if maximum >= 100
            else "partial"
            if partial
            else "aligned"
        )
        streams.append(
            dict(
                stream_index=a["stream_index"],
                status=status,
                partial=partial,
                start_offset_ms=float(first) if first is not None else None,
                end_offset_ms=float(last) if last is not None else None,
                duration_delta_ms=float(delta) if delta is not None else None,
                discontinuities=a["discontinuities"],
                decoded_frames=a["decoded_frames"],
                sample_count=a["sample_count"],
                missing_timestamp_count=a["missing_timestamp_count"],
            )
        )
    order = {"aligned": 0, "unavailable": 1, "partial": 2, "offset_detected": 3, "large_offset": 4}
    return dict(
        method="stream-timeline-v1",
        video_stream_index=video["stream_index"],
        status=max((a["status"] for a in streams), key=order.get, default="no_audio"),
        partial=any(a["partial"] for a in streams),
        audio_streams=streams,
    )


def deep(binary, path, profile, cfg):
    video = profile["video"]
    cmd = [
        binary,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-noautorotate",
        "-copyts",
        "-i",
        str(path.absolute()),
        "-map",
        f"0:{video['stream_index']}",
        "-an",
        "-sn",
        "-dn",
        "-fps_mode",
        "passthrough",
        "-c:v",
        "rawvideo",
        "-threads",
        "1",
    ]
    if video["pix_fmt"]:
        cmd.extend(["-pix_fmt", "+" + video["pix_fmt"]])
    cmd.extend(["-f", "framehash", "-hash", "sha256", "-"])
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL
        )
    except OSError as e:
        raise Error("E_FFMPEG", "FFmpeg tidak dapat dijalankan.") from e
    stopped = threading.Event()
    errors = bytearray()

    def stop():
        stopped.set()
        if proc.poll() is None:
            proc.kill()

    def drain():
        while chunk := proc.stderr.read(4096):
            errors.extend(chunk[: 4096 - len(errors)])

    timer = threading.Timer(cfg.audit_timeout, stop)
    reader = threading.Thread(target=drain)
    frames = identical = runs = 0
    base = first = previous = last_duration = run_start = last_pts = None
    run_count = 0
    longest = 0
    findings = []
    digest = hashlib.sha256(b"sift-timeline-v1\n")

    def finish_run(end):
        nonlocal runs, longest
        if run_count >= 2:
            runs += 1
            ms = float((end - run_start) * 1000)
            longest = max(longest, ms)
            if run_count >= 3 and ms >= 500:
                findings.append(
                    dict(
                        start_ms=float((run_start - first) * 1000),
                        end_ms=float((end - first) * 1000),
                        type="potential_freeze",
                    )
                )
                findings.sort(key=lambda r: r["end_ms"] - r["start_ms"], reverse=True)
                del findings[20:]
                return 1
        return 0

    freezes = 0
    with proc:
        reader.start()
        timer.start()
        try:
            while line := proc.stdout.readline(4097):
                if len(line) > 4096:
                    stop()
                    break
                if line.startswith(b"#tb 0:"):
                    base = fraction(line.split(b":", 1)[1].strip().decode())
                if line.startswith(b"#") or not line.strip():
                    continue
                fields = line.decode("ascii", "replace").strip().split(",")
                try:
                    if (
                        not base
                        or len(fields) != 6
                        or not re.fullmatch(r"[0-9a-f]{64}", fields[-1].strip())
                    ):
                        raise ValueError
                    pts, duration = int(fields[2]) * base, int(fields[3]) * base
                except (ValueError, TypeError):
                    stop()
                    break
                if frames >= cfg.audit_max_frames:
                    stop()
                    break
                frames += 1
                if first is None:
                    first = pts
                rel = pts - first
                digest.update(f"{rel.numerator}/{rel.denominator}\n".encode())
                current = fields[-1].strip()
                if current == previous:
                    identical += 1
                    run_count += 1
                else:
                    if previous is not None:
                        freezes += finish_run(last_pts + last_duration)
                    run_start, run_count = pts, 1
                previous, last_pts, last_duration = current, pts, duration
            proc.wait()
        finally:
            timer.cancel()
            timer.join()
            if proc.poll() is None:
                proc.kill()
            reader.join()
    if not stopped.is_set() and (proc.returncode or errors or not frames):
        raise Error("E_QUALITY", "Decode frame video gagal.")
    if frames:
        freezes += finish_run(last_pts + last_duration)
        if last_duration:
            digest.update(f"last={last_duration.numerator}/{last_duration.denominator}\n".encode())
    complete = (
        not stopped.is_set()
        and frames == video["frames_read"]
        and digest.hexdigest() == video["timeline_sha256"]
    )
    return dict(
        method="decoded-framehash-v1",
        pixel_format=video["pix_fmt"],
        status="complete" if complete else "limited",
        frames_checked=frames,
        identical_consecutive_frames=identical,
        identical_run_count=runs,
        identical_ratio=identical / (frames - 1) if frames > 1 else None,
        longest_identical_run_ms=longest,
        potential_freeze_count=freezes,
        findings=findings,
    )


def fields(result, profile=None, frame=None):
    result["frame_integrity"] = frame or {"status": "not_run"}
    result["av_sync"] = (
        profile.get("av_sync", {"status": "unavailable"}) if profile else {"status": "not_run"}
    )
    if profile:
        result["timeline"] = profile["video"].get("timing")
        for warning in ("TIMELINE_GAP", "AV_OFFSET_DETECTED"):
            if warning in profile["warnings"] and warning not in result["warnings"]:
                result["warnings"].append(warning)
    if frame:
        if frame["status"] == "limited":
            result["warnings"].append("FRAME_AUDIT_LIMITED")
        if frame["potential_freeze_count"]:
            result["warnings"].append("POTENTIAL_FREEZE")
