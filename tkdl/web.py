import json
import sqlite3
import sys
from argparse import Namespace
from contextlib import closing
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer as HTTPServer
from pathlib import Path
from threading import BoundedSemaphore

from . import cache, gallery, history
from . import preview as preview_service
from .cli import execute
from .config import load
from .duplicates import POLICIES
from .models import Error
from .photos import incomplete_folders, normalize_indices, select_photos


def media_options(data, default, *, preview=False):
    if not isinstance(data.get("url"), str) or not 0 < len(data["url"].strip()) <= 2048:
        raise ValueError
    if "reference" in data or "require_original" in data:
        raise ValueError
    legacy = "mode" in data
    if legacy:
        if (
            "format" in data
            or data["mode"] not in ("mp4", "hd", "wm", "mp3")
            or "photos" in data
            or "gallery_id" in data
        ):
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
            "photos",
            "gallery_id",
            "audit",
            "resume",
        }
        if (
            data.keys() - allowed
            or data.get("format") not in ("auto", "mp4", "mp3", "photo")
            or ("quality" in data and data["quality"] not in ("standard", "hd", "best", "source"))
            or ("photo_output" in data and data["photo_output"] not in ("file", "folder", "zip"))
            or ("provider" in data and data["provider"] not in ("auto", "tikwm", "tiktokio"))
            or ("name" in data and data["name"] not in ("id", "title"))
            or any(
                key in data and type(data[key]) is not bool
                for key in ("watermark", "with_audio", "save_meta", "audit", "resume")
            )
        ):
            raise ValueError
    if any(key in data and type(data[key]) is not bool for key in ("audit", "resume")):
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
    args.audit = data.get("audit", False)
    args.resume = data.get("resume")
    args.duplicate = data.get("duplicate", "auto")
    args.photo_selection = None
    args.gallery_snapshot = None
    if "photos" in data or "gallery_id" in data:
        if (
            preview
            or not valid_gallery_id(data.get("gallery_id"))
            or data.get("format") not in ("auto", "photo")
            or not isinstance(data.get("photos"), list)
            or any(type(index) is not int or index <= 0 for index in data["photos"])
        ):
            raise ValueError
        args.photo_selection = data["photos"]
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


def valid_gallery_id(value):
    return isinstance(value, str) and 0 < len(value) <= 128


def error_response(error):
    result = {"error": error.code, "message": str(error)}
    if hasattr(error, "path"):
        result["path"] = str(error.path)
    if hasattr(error, "photo_total"):
        result["photo_total"] = error.photo_total
    status = {
        "E_GALLERY_STALE": 409,
        "E_HISTORY_NOT_FOUND": 404,
        "E_COMPARISON_NOT_FOUND": 404,
        "E_COMPARISON_STALE": 409,
        "E_SELECTION": 422,
        "E_INPUT": 400,
        "E_BUSY": 429,
    }.get(error.code, 422)
    return status, result


class ThreadingHTTPServer(HTTPServer):
    def __init__(self, *args, **kwargs):
        self.gallery_registry = gallery.GalleryRegistry()
        super().__init__(*args, **kwargs)


class Handler(BaseHTTPRequestHandler):
    workers = BoundedSemaphore(2)

    def reply(self, status, body, mime="application/json"):
        try:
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
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # The browser may cancel a stale thumbnail request.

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
        if self.path not in (
            "/download",
            "/compare",
            "/compare/select",
            "/compare/cancel",
            "/preview",
            "/gallery/thumbnails",
            "/history",
            "/history/detail",
        ):
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            if self.path in ("/download", "/preview", "/compare"):
                args = media_options(data, self.server.options, preview=self.path == "/preview")
                args.compare = self.path == "/compare"
                if args.compare and (
                    "mode" in data
                    or args.format not in ("auto", "mp4")
                    or args.quality not in (None, "source")
                    or args.photo_selection is not None
                    or args.with_audio
                    or args.photo_output is not None
                ):
                    raise ValueError
                if self.path == "/preview":
                    args.gallery_registry = self.server.gallery_registry
                elif args.photo_selection is not None:
                    args.gallery_snapshot = self.server.gallery_registry.get(data["gallery_id"])
                    args.photo_selection = [
                        photo.index
                        for photo in select_photos(
                            args.gallery_snapshot.meta, args.photo_selection, load(args).max_photos
                        )
                    ]
                heavy = True
            elif self.path in ("/compare/select", "/compare/cancel"):
                from .comparison import CANDIDATE_ID, SESSION_ID

                expected = (
                    {"comparison_id", "candidate_id"}
                    if self.path.endswith("/select")
                    else {"comparison_id"}
                )
                if (
                    data.keys() != expected
                    or not isinstance(data["comparison_id"], str)
                    or not SESSION_ID.fullmatch(data["comparison_id"])
                    or (
                        "candidate_id" in data
                        and (
                            not isinstance(data["candidate_id"], str)
                            or not CANDIDATE_ID.fullmatch(data["candidate_id"])
                        )
                    )
                ):
                    raise ValueError
                heavy = True
            elif self.path == "/gallery/thumbnails":
                if (
                    data.keys() != {"gallery_id", "indices"}
                    or not valid_gallery_id(data["gallery_id"])
                    or not isinstance(data["indices"], list)
                    or not 1 <= len(data["indices"]) <= gallery.THUMBNAIL_BATCH
                    or any(type(index) is not int or index <= 0 for index in data["indices"])
                ):
                    raise ValueError
                snapshot = self.server.gallery_registry.get(data["gallery_id"])
                indices = normalize_indices(data["indices"], gallery.THUMBNAIL_BATCH)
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
        except Error as e:
            return self.json_reply(*error_response(e))
        except (ValueError, RecursionError):
            return self.json_reply(
                400, {"error": "E_INPUT", "message": "Periksa parameter permintaan."}
            )
        except OSError:
            return self.json_reply(
                500, {"error": "E_IO", "message": "Konfigurasi tidak dapat dibaca."}
            )
        if heavy and not self.workers.acquire(False):
            return self.json_reply(429, {"message": "Dua operasi aktif. Coba lagi nanti."})
        try:
            if self.path in ("/download", "/preview", "/compare"):
                result, status = execute(args)
                http_status = (
                    error_response(Error(result["error"], result["message"]))[0] if status else 200
                )
                return self.json_reply(http_status, result)
            if self.path in ("/compare/select", "/compare/cancel"):
                from .comparison import operate

                result = operate(
                    load(self.server.options), data["comparison_id"], data.get("candidate_id")
                )
                return self.json_reply(200, result)
            if self.path == "/gallery/thumbnails":
                with self.server.gallery_registry.thumbnail_batch(snapshot):
                    result = preview_service.gallery_thumbnails(
                        snapshot, indices, load(self.server.options).timeout_read
                    )
                return self.json_reply(200, result)
            with closing(cache.connect()) as db:
                if self.path == "/history":
                    result = history.list_entries(db, *query)
                else:
                    result = history.detail(db, entry_id, heavy)
            return self.json_reply(200, result)
        except Error as e:
            return self.json_reply(*error_response(e))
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
