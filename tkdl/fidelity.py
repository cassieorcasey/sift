"""Source policy v1. All media profiles describe bytes already received."""

from fractions import Fraction
from pathlib import Path

from .history import file_info
from .inspection import inspect, ratio
from .models import Error, VideoQuality


def pending(args):
    return dict(
        integrity_status="pending",
        fidelity_scan_status="pending",
        original_status="pending" if args.reference else "not_checked",
    )


def reference(args, cfg, binary=None):
    if args.reference is None:
        return None
    try:
        if "://" in args.reference or args.reference.startswith(("//", "\\\\")):
            raise ValueError
        path = Path(args.reference).expanduser()
        if not path.is_file() or path.resolve().drive.startswith("\\\\"):
            raise ValueError
        before = path.stat()
        if not 0 < before.st_size <= cfg.max_bytes:
            raise ValueError
        with path.open("rb") as stream:
            if stream.read(8)[4:] != b"ftyp":
                raise ValueError
        if not binary:
            return None
        digest = file_info(path)["sha256"]
        profile = inspect(binary, path, cfg)
        after = path.stat()
        if (
            before.st_ino != after.st_ino
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != after.st_size
            or file_info(path)["sha256"] != digest
        ):
            raise ValueError
        args.reference_sha256 = digest
        return profile | dict(sha256=digest)
    except (OSError, ValueError, RuntimeError, Error):
        raise Error(
            "E_REFERENCE", "Referensi MP4 lokal tidak valid, berubah, atau melebihi batas."
        ) from None


def match(a, b, key):
    return a.get(key) is not None and a[key] == b.get(key)


def comparison(profile, ref):
    v, r = profile["video"], ref["video"]
    fps, target = ratio(v["observed_fps_ratio"]), ratio(r["observed_fps_ratio"])
    diff = abs(fps - target) / target if fps and target else None
    x, y = profile["container"]["duration_s"], ref["container"]["duration_s"]
    span, base = ratio(v["timestamp_span_s"]), ratio(r["timestamp_span_s"])
    tol = max(2 * (ratio(r["time_base"]) or 0), 1 / target if target else 0)
    fields = (
        "rotation",
        "sample_aspect_ratio",
        "display_aspect_ratio",
        "codec",
        "profile",
        "pix_fmt",
        "bit_depth",
        "color_range",
        "color_space",
        "color_primaries",
        "color_transfer",
    )
    audio = profile["audio_streams"]
    expected = ref["audio_streams"]
    pairs = [
        {
            k: match(a, b, k)
            for k in (
                "codec",
                "profile",
                "sample_rate_hz",
                "channels",
                "channel_layout",
                "duration_s",
                "start_time_s",
                "sample_count",
            )
        }
        for a, b in zip(audio, expected)
    ]
    result = dict(
        sha256=ref["sha256"],
        frame_rate_match=diff is not None and diff <= Fraction(1, 1000),
        duration_match=x is not None and y is not None and abs(x - y) <= max(1, y * 0.02),
        timeline_match=match(v, r, "timeline_sha256"),
        span_match=bool(span and base and abs(span - base) <= tol),
        resolution_match=match(v, r, "width") and match(v, r, "height"),
        frames_match=v["scan_status"] == r["scan_status"] == "complete"
        and match(v, r, "frames_read"),
        cadence_match=v["cadence"] != "unknown" and match(v, r, "cadence"),
        audio_count_match=len(audio) == len(expected),
        audio_fields=pairs,
        video_fields={k: match(v, r, k) for k in fields},
    )
    return result, diff


def rank(profile, ref):
    v = profile["video"]
    a = profile["audio_streams"]
    complete = v["scan_status"] == "complete"
    fps = ratio(v["observed_fps_ratio"]) or 0
    bitrate = v["bitrate_bps"] or 0
    group = tuple(
        v[k] for k in ("codec", "profile", "pix_fmt", "width", "height", "observed_fps_ratio")
    )
    if ref:
        c, delta = comparison(profile, ref)
        fields = c["video_fields"]
        target = ref["video"]["bitrate_bps"]
        comparable = (
            target
            and bitrate
            and c["resolution_match"]
            and c["frame_rate_match"]
            and all(fields[k] for k in ("codec", "profile", "pix_fmt"))
        )
        return (
            profile["sha256"] == ref["sha256"],
            complete,
            c["duration_match"],
            bool(a) == bool(ref["audio_streams"]),
            c["timeline_match"],
            c["frames_match"],
            c["cadence_match"],
            c["span_match"],
            c["frame_rate_match"],
            -delta if delta is not None else -float("inf"),
            c["resolution_match"],
            fields["rotation"],
            fields["display_aspect_ratio"],
            sum(fields.values()),
            c["audio_count_match"],
            sum(sum(p.values()) for p in c["audio_fields"]),
            -abs(target - bitrate) if comparable else -float("inf"),
        )
    # Compare bitrate only within the first tied, fully known encoding group.
    return (
        complete,
        profile["audio_status"] == "verified",
        v["width"] * v["height"],
        min(v["width"], v["height"]),
        fps,
        v["bit_depth"] or 0,
        sum(
            v[k] is not None
            for k in ("color_range", "color_space", "color_transfer", "color_primaries")
        ),
        max(((s["channels"] or 0, s["sample_rate_hz"] or 0) for s in a), default=(0, 0)),
        group,
        bitrate,
    )


class Search:
    def __init__(self, ref):
        self.ref = ref
        self.profiles = {}
        self.rows = []
        self.scores = []
        self.best = None
        self.selected = None

    def evaluate(self, binary, path, cfg, meta, variant):
        digest = file_info(path)["sha256"]
        if digest not in self.profiles:
            self.profiles[digest] = inspect(binary, path, cfg) | dict(sha256=digest)
        p = self.profiles[digest]
        v = p["video"]
        measured = VideoQuality(
            v["width"], v["height"], v["observed_fps"], v["bitrate_bps"], v["codec"]
        )
        row = dict(
            provider=meta.provider,
            variant=variant.kind,
            status="evaluated",
            width=v["width"],
            height=v["height"],
            fps=v["observed_fps"],
            codec=v["codec"],
            bitrate_bps=v["bitrate_bps"],
            cadence=v["cadence"],
            scan=v["scan_status"],
            audio=p["audio_status"],
            warnings=p["warnings"],
        )
        self.rows.append(row)
        score = rank(p, self.ref)
        self.scores.append(score)
        better = self.best is None
        if self.best is not None:
            if self.ref:
                better = score > self.best
            else:
                better = score[:-2] > self.best[:-2] or (
                    score[:-2] == self.best[:-2]
                    and all(score[-2])
                    and score[-2] == self.best[-2]
                    and score[-1] > self.best[-1]
                )
        if better:
            self.best, self.selected, self.profile = score, row, p
        return measured, better

    def explain(self):
        criteria = (
            "kelengkapan pemindaian",
            "audio terverifikasi",
            "jumlah piksel",
            "sisi terpendek",
            "FPS terukur",
            "kedalaman bit",
            "metadata warna",
            "kanal dan sample rate",
        )
        reasons = set()
        for row, score in zip(self.rows, self.scores):
            if row is self.selected:
                continue
            for field, a, b in zip(criteria, self.best, score):
                if a != b:
                    reasons.add(field)
                    break
            else:
                if all(score[-2]) and score[-2] == self.best[-2] and self.best[-1] > score[-1]:
                    reasons.add("bitrate pada profil setara")
                else:
                    reasons.add("urutan provider dan varian")
        if not reasons:
            return "Hanya satu kandidat yang lolos pemeriksaan."
        return "Kandidat dipilih berdasarkan " + ", ".join(sorted(reasons)) + "."

    def report(self, result, failures, args):
        p = self.profile
        v = p["video"]
        self.selected["status"] = "selected"
        warnings = result["warnings"]
        warnings.extend(p["warnings"])
        if failures or any(row["scan"] != "complete" for row in self.rows):
            result["quality_status"] = "partial"
            warnings.append("FIDELITY_PARTIAL")
        if any(
            row["width"] * row["height"] < v["width"] * v["height"]
            and row["fps"]
            and v["observed_fps"]
            and row["fps"] > v["observed_fps"]
            for row in self.rows
        ):
            warnings.append("RESOLUTION_FPS_TRADEOFF")
        hint = result["duration_s"]
        duration = p["container"]["duration_s"]
        if hint and duration and abs(duration - hint) > max(1, hint * 0.02):
            warnings.append("DURATION_MISMATCH")
        original = "not_checked"
        evidence = None
        reason = self.explain() if not self.ref else None
        if self.ref:
            evidence, _ = comparison(p, self.ref)
            if p["sha256"] == self.ref["sha256"]:
                original = "original_matched"
                reason = "SHA-256 kandidat identik dengan referensi lokal."
            elif args.require_original:
                raise Error(
                    "E_ORIGINAL_UNAVAILABLE", "Tidak ada kandidat identik dengan referensi."
                )
            else:
                original = "original_mismatch"
                warnings.append("ORIGINAL_MISMATCH")
                reason = (
                    "Kandidat terdekat menurut durasi, audio, timeline, FPS dan profil referensi."
                )
                if (
                    not evidence["duration_match"]
                    and duration
                    and self.ref["container"]["duration_s"]
                ):
                    warnings.append("DURATION_MISMATCH")
        rejected = [
            dict(
                provider=name, status="excluded", error=e.code, variant=getattr(e, "variant", None)
            )
            for name, e in failures
        ]
        result.update(
            integrity_status="pending",
            original_status=original,
            fidelity_scan_status=v["scan_status"],
            fidelity=dict(
                policy_version=1,
                scan_completed=p["scan_completed"],
                source_sha256=p["sha256"],
                video=v,
                audio_streams=p["audio_streams"],
                audio_status=p["audio_status"],
                container=p["container"],
                reference=evidence,
                selection_reason=reason,
                candidates=(self.rows + rejected)[:64],
            ),
        )


def verify(result, path):
    proof = result["fidelity"]
    try:
        digest = file_info(path)["sha256"]
    except OSError:
        digest = None
    if digest != proof["source_sha256"]:
        error = Error("E_INTEGRITY", f"SHA-256 hasil tidak dapat diverifikasi di {path}.")
        error.path = path
        raise error
    proof["output_sha256"] = digest
    result["integrity_status"] = "source_verified"
