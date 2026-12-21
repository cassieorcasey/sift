import json
import sqlite3
import sys
from argparse import Namespace
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore

from . import cache, history
from .cli import execute
from .config import load
from .duplicates import POLICIES
from .models import Error
from .photos import incomplete_folders


def media_options(data, default, *, preview=False):
    if not isinstance(data.get("url"), str) or not 0 < len(data["url"].strip()) <= 2048:
        raise ValueError
    legacy = "mode" in data
    if legacy:
        if "format" in data or data["mode"] not in ("mp4", "hd", "wm", "mp3"):
            raise ValueError
    else:
        allowed = {
            "url",
            "format",
            "quality",
            "watermark",
            "photo_output",
            "with_audio",
            "duplicate",
            "provider",
            "name",
            "save_meta",
        }
        if (
            data.keys() - allowed
            or data.get("format") not in ("auto", "mp4", "mp3", "photo")
            or ("quality" in data and data["quality"] not in ("standard", "hd", "best"))
            or ("photo_output" in data and data["photo_output"] not in ("folder", "zip"))
            or ("provider" in data and data["provider"] not in ("auto", "tikwm", "tiktokio"))
            or ("name" in data and data["name"] not in ("id", "title"))
            or any(
                key in data and type(data[key]) is not bool
                for key in ("watermark", "with_audio", "save_meta")
            )
        ):
            raise ValueError
    if data.get("duplicate", "auto") not in POLICIES:
        raise ValueError
    args = Namespace(**vars(default))
    args.url = data["url"]
    args.quiet = True
    args.web = False
    args.preview = preview
    args.thumbnail = preview
    if preview:
        args.dry_run = False
    args.duplicate = data.get("duplicate", "auto")
    if legacy:
        args.format = "mp3" if data["mode"] == "mp3" else "mp4"
        args.hd = data["mode"] == "hd"
        args.wm = data["mode"] == "wm"
        args.quality, args.photo_output, args.with_audio = None, None, False
    else:
        args.format = data["format"]
        args.quality = data.get("quality")
        args.hd = False
        args.wm = data.get("watermark", False)
        args.photo_output = data.get("photo_output")
        args.with_audio = data.get("with_audio", False)
        args.provider = data.get("provider", args.provider)
        args.name = data.get("name", args.name)
        args.save_meta = data.get("save_meta", args.save_meta)
    args.conditional_options = args.format == "auto"
    return args


class Handler(BaseHTTPRequestHandler):
    workers = BoundedSemaphore(2)

    def reply(self, status, body, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def json_reply(self, status, result):
        self.reply(status, json.dumps(result).encode("utf-8"))

    def local(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if self.path != "/" or not self.local():
            return self.send_error(404)
        self.reply(200, Path(__file__).with_name("index.html").read_bytes(), "text/html")

    def do_POST(self):
        if (
            not self.local()
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or self.headers.get_content_type() != "application/json"
        ):
            return self.send_error(403)
        if self.path not in ("/download", "/preview", "/history", "/history/detail"):
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            if self.path in ("/download", "/preview"):
                args = media_options(data, self.server.options, preview=self.path == "/preview")
                heavy = True
            elif self.path == "/history":
                if data.keys() - {"search", "format", "limit", "offset"} or any(
                    value is None for value in data.values()
                ):
                    raise ValueError
                query = history.validate_list(
                    data.get("search"), data.get("format"), data.get("limit"), data.get("offset")
                )
                heavy = False
            else:
                if data.keys() - {"id", "verify"} or type(data.get("verify", False)) is not bool:
                    raise ValueError
                entry_id = data.get("id")
                history.validate_detail(entry_id)
                heavy = data.get("verify", False)
        except (ValueError, RecursionError, Error):
            return self.json_reply(
                400, {"error": "E_INPUT", "message": "Periksa parameter permintaan."}
            )
        if heavy and not self.workers.acquire(False):
            return self.json_reply(429, {"message": "Dua operasi aktif. Coba lagi nanti."})
        try:
            if self.path in ("/download", "/preview"):
                result, status = execute(args)
                return self.json_reply(422 if status else 200, result)
            with closing(cache.connect()) as db:
                if self.path == "/history":
                    result = history.list_entries(db, *query)
                else:
                    result = history.detail(db, entry_id, heavy)
            return self.json_reply(200, result)
        except Error as e:
            return self.json_reply(
                404 if e.code == "E_HISTORY_NOT_FOUND" else 400,
                {"error": e.code, "message": str(e)},
            )
        except (sqlite3.Error, OSError):
            return self.json_reply(500, {"error": "E_IO", "message": "Riwayat tidak dapat dibaca."})
        finally:
            if heavy:
                self.workers.release()


def serve(args):
    try:
        for path in incomplete_folders(load(args).output_dir.absolute()):
            print(f"INCOMPLETE_ALBUM: Album terputus tersimpan di {path}.", file=sys.stderr)
        with ThreadingHTTPServer(("127.0.0.1", 8765), Handler) as server:
            server.options = args
            print("Sift  http://127.0.0.1:8765  (Ctrl+C untuk berhenti)", flush=True)
            server.serve_forever()
    except OSError as e:
        print(f"E_IO Periksa port 8765 ({e}).")
        return 4
