import json
import sys
import time
from datetime import datetime


class Progress:
    def __init__(self, quiet):
        self.quiet = quiet
        self.last = 0

    def update(self, size, total):
        if self.quiet or time.monotonic() - self.last < 0.25:
            return
        self.last = time.monotonic()
        bar = ""
        if total:
            n = min(20, 20 * size // total)
            bar = f"[{'#' * n}{'-' * (20 - n)}] {100 * size / total:.0f}% "
        print(f"\r{bar}{size / 1e6:.2f} MB", end="", file=sys.stderr, flush=True)

    def finish(self):
        if self.last:
            print(file=sys.stderr)


def emit(result, json_mode, quiet):
    if json_mode:
        print(json.dumps(result))
    elif "error" in result:
        print(result["error"], result["message"], file=sys.stderr)
    elif not quiet:
        if result.get("operation") in ("history", "history_detail"):
            emit_history(result)
            return
        if result.get("operation") == "preview":
            emit_preview(result)
            return
        if result.get("operation") == "compare":
            print("Comparison", result["comparison_id"], "·", result["expires_in"], "detik")
            for c in result["candidates"]:
                print(
                    c.get("candidate_id", "-"),
                    c["provider"],
                    c["variant"],
                    c["status"],
                    c.get("width", "?"),
                    "x",
                    c.get("height", "?"),
                    c.get("fps", "?"),
                    c.get("av_sync_status", ""),
                    c.get("frame_integrity_status", ""),
                    "· Rekomendasi" if c.get("candidate_id") == result["recommended_id"] else "",
                )
            print("sift --choose", result["comparison_id"], "--candidate", result["recommended_id"])
            return
        if result.get("operation") == "cancel_comparison":
            print("Sesi dibatalkan:", result["comparison_id"])
            return
        print(result["canonical_url"], result["video_id"], result["provider"], result["variant"])
        print(
            "Rencana"
            if result["dry_run"]
            else (
                "Sudah tersedia · menggunakan unduhan sebelumnya"
                if result.get("download_status") == "reused"
                else "Tersimpan"
            ),
            result["path"],
            result.get("bytes", ""),
        )
        if result.get("quality_status"):
            quality = result.get("quality")
            print(f"Kualitas {result['quality_requested']} · {result['quality_status']}")
            if quality:
                bitrate = quality["bitrate_bps"]
                bitrate_text = f"{bitrate / 1e6:.2f} Mbps" if bitrate else "bitrate ?"
                print(
                    f"{quality['width']} × {quality['height']} · "
                    f"{quality['fps'] or '?'} FPS · "
                    f"{bitrate_text} · {quality['codec'] or '?'}"
                )
        if proof := result.get("fidelity"):
            video = proof["video"]
            print(
                video["observed_fps_ratio"] or "?",
                "FPS",
                video["cadence"].upper(),
                video["frames_read"],
                "frame",
                video["scan_status"],
            )
            print(
                result["integrity_status"],
                result["original_status"],
                "Audio",
                proof["audio_status"],
            )
            for a in proof["audio_streams"]:
                print(a["codec"], a["channels"], "kanal", a["sample_rate_hz"], "Hz")
            print(proof["selection_reason"])
            for c in proof["candidates"]:
                print(c["provider"], c.get("variant"), c["status"], c.get("error", ""))
        elif result.get("quality_requested") == "source":
            print("Inspeksi frame, audio dan hash menunggu transfer.")
            for c in result.get("candidates", []):
                print(c["provider"], c["variant"])
        if result.get("photo_count"):
            print(
                f"{result['photo_count']} dari {result.get('photo_total', result['photo_count'])} foto · {result['photo_output']}"
                + (" · audio MP3" if result["audio_included"] else "")
            )
            if result.get("selected_photos"):
                print("  Indeks", ", ".join(map(str, result["selected_photos"])))
            if result.get("extension_pending"):
                print("  Ekstensi gambar ditentukan setelah transfer.")
        emit_audit(result)
        for warning in result.get("warnings", []):
            print(warning, file=sys.stderr)


def emit_audit(result):
    if result.get("selection_mode"):
        print("Pilihan", result["selection_mode"], result.get("selected_candidate_id") or "")
    for key in ("timeline", "frame_integrity", "av_sync", "transfer"):
        if result.get(key):
            print(key, json.dumps(result[key], ensure_ascii=False))


def emit_history(result):
    entries = result.get("entries", [result.get("entry")])
    if not entries:
        print("Riwayat kosong.")
    for entry in entries:
        stamp = datetime.fromisoformat(entry["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
        label = " · Legacy" if entry["legacy"] else ""
        print(
            f"#{entry['id']} · {entry['title'] or entry['media_id']} · "
            f"{entry['output_format']} · {entry['file_status']}{label}"
        )
        print(f"  {entry['author'] or '?'} · {entry['bytes'] or 0:,} byte · {stamp}")
        print(f"  {entry['output_path']}")
        if entry["output_format"] == "photo":
            selected = entry.get("selected_photos")
            if selected:
                print(
                    f"  {len(selected)} dari {entry['photo_total']} foto · {entry['photo_output']}"
                    + (" · Seluruh postingan" if entry.get("selection_inferred") else "")
                )
                if result["operation"] == "history_detail":
                    print("  Indeks", ", ".join(map(str, selected)))
            else:
                print("  Pilihan foto tidak diketahui.")
        if result["operation"] == "history_detail":
            snapshot = entry.get("result") or {}
            if snapshot.get("fidelity"):
                print(
                    snapshot["integrity_status"],
                    snapshot["original_status"],
                    json.dumps(snapshot["fidelity"]),
                )
            emit_audit(snapshot)
            if snapshot.get("quality"):
                print("  Kualitas", json.dumps(snapshot["quality"], ensure_ascii=False))
            for member in entry["files"]:
                print(f"  {member['role']} · {member['name']} · {member['bytes']} byte")
    if "total" in result:
        print(f"{len(entries)} dari {result['total']} entri (offset {result['offset']})")
    if "verification" in result:
        print("Verifikasi SHA-256", result["verification"]["status"])
        for member in result["verification"]["files"]:
            print(f"  {member['name']} · {member['status']}")


def emit_preview(result):
    print(
        result["title"] or result["video_id"], "· @" + result["author"], "·", result["media_type"]
    )
    print(result["canonical_url"])
    if result["media_type"] == "photo":
        print(
            f"{result['photo_count']} foto · soundtrack {'tersedia' if result['audio_available'] else 'tidak tersedia'}"
        )
        for photo in result["photos"]:
            hint = ""
            if photo["width_hint"] and photo["height_hint"]:
                hint = f" · {photo['width_hint']} × {photo['height_hint']} (metadata)"
            print(f"  Foto {photo['index']}{hint}")
        if result.get("selected_photos"):
            print(
                "Pilihan",
                ", ".join(map(str, result["selected_photos"])),
                f"· {result['photo_output']}",
            )
    elif result["duration_s"] is not None:
        print(f"Durasi {result['duration_s']} detik")
    print("Format", ", ".join(result["formats_available"]))
    if result["format"] == "mp4":
        print(f"Kualitas {result['quality_requested']} · belum diverifikasi")
    if result.get("quality_requested") == "source":
        print("FPS aktual, audio dan hash diperiksa setelah transfer.")
    for candidate in result["candidates"]:
        hint = ""
        if candidate.get("width_hint") and candidate.get("height_hint"):
            hint = f" · {candidate['width_hint']} × {candidate['height_hint']} (metadata)"
        print(f"  {candidate['provider']} · {candidate['variant']}{hint}")
    print("Perkiraan output", result["path"])
    if result.get("extension_pending"):
        print("Ekstensi gambar ditentukan setelah transfer.")
    for entry in result["previous_downloads"]:
        previous_quality = (
            " · kualitas terdahulu partial" if entry.get("quality_status") == "partial" else ""
        )
        print(
            f"  Riwayat #{entry['history_id']} · {entry['file_status']} · "
            f"{'opsi cocok' if entry['matches_request'] else 'opsi berbeda'}{previous_quality}"
        )
    for warning in result["warnings"]:
        print(warning, file=sys.stderr)
