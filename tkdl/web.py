import json
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore

from .cli import execute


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

    def local(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if self.path != "/" or not self.local():
            return self.send_error(404)
        self.reply(200, Path(__file__).with_name("index.html").read_bytes(), "text/html")

    def do_POST(self):
        if (
            not self.local()
            or self.path != "/download"
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or self.headers.get_content_type() != "application/json"
        ):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("url"), str)
                or data.get("mode") not in ("mp4", "hd", "wm", "mp3")
            ):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply(400, b'{"message":"Periksa URL dan format."}')
        if not self.workers.acquire(False):
            return self.reply(429, b'{"message":"Dua unduhan aktif. Coba lagi nanti."}')
        try:
            args = Namespace(**vars(self.server.options))
            args.url = data["url"]
            args.quiet = True
            args.format = "mp3" if data["mode"] == "mp3" else "mp4"
            args.hd = data["mode"] == "hd"
            args.wm = data["mode"] == "wm"
            result, status = execute(args)
            self.reply(422 if status else 200, json.dumps(result).encode())
        finally:
            self.workers.release()


def serve(args):
    try:
        with ThreadingHTTPServer(("127.0.0.1", 8765), Handler) as server:
            server.options = args
            print("Sift  http://127.0.0.1:8765  (Ctrl+C untuk berhenti)", flush=True)
            server.serve_forever()
    except OSError as e:
        print(f"E_IO Periksa port 8765 ({e}).")
        return 4
