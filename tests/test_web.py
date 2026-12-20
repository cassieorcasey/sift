from threading import Thread

import requests

from tkdl.cli import parser
from tkdl.web import Handler, ThreadingHTTPServer


def test_local_form(monkeypatch):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.options = parser().parse_args(["--web"])
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with requests.Session() as client:
                client.trust_env = False
                assert "Unduh dari TikTok" in client.get(url).text
                data = {"url": "tiktok.com/@demo/video/123", "mode": "hd"}
                assert client.post(url + "/download", json=data).status_code == 403
                client.headers["Origin"] = url
                assert client.post(url + "/download", json={"mode": "exe"}).status_code == 400
                monkeypatch.setattr(
                    "tkdl.web.execute", lambda args: ({"hd": args.hd, "path": args.output}, 0)
                )
                assert client.post(url + "/download", json=data | {"output": "evil"}).json() == {
                    "hd": True,
                    "path": None,
                }
                for invalid in (
                    {"url": "a" * 2049, "format": "photo"},
                    {"url": data["url"], "format": "auto", "quality": "ultra"},
                    {"url": data["url"], "format": "photo", "with_audio": "true"},
                    {"url": data["url"], "format": "mp4", "watermark": 1},
                ):
                    assert client.post(url + "/download", json=invalid).status_code == 400
                monkeypatch.setattr(
                    "tkdl.web.execute",
                    lambda args: (
                        (
                            {
                                name: getattr(args, name)
                                for name in (
                                    "format",
                                    "quality",
                                    "photo_output",
                                    "with_audio",
                                    "wm",
                                    "conditional_options",
                                )
                            }
                        ),
                        0,
                    ),
                )
                payload = {
                    "url": data["url"],
                    "format": "auto",
                    "quality": "best",
                    "photo_output": "zip",
                    "with_audio": True,
                    "watermark": True,
                }
                expected = {
                    "format": "auto",
                    "quality": "best",
                    "photo_output": "zip",
                    "with_audio": True,
                    "wm": True,
                    "conditional_options": True,
                }
                assert client.post(url + "/download", json=payload).json() == expected
                client.headers["Origin"] = "https://example.org"
                assert client.post(url + "/download", json=payload).status_code == 403
                client.headers["Origin"] = url
                assert Handler.workers.acquire(False)
                assert Handler.workers.acquire(False)
                try:
                    assert client.post(url + "/download", json=payload).status_code == 429
                finally:
                    Handler.workers.release()
                    Handler.workers.release()
        finally:
            server.shutdown()
            thread.join()
