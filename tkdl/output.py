import json
import sys
import time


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
        print(result["canonical_url"], result["video_id"], result["provider"], result["variant"])
        print(
            "Rencana" if result["dry_run"] else "Tersimpan", result["path"], result.get("bytes", "")
        )
