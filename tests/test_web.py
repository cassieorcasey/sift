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
        finally:
            server.shutdown()
            thread.join()
