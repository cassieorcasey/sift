import json
from contextlib import closing
from unittest.mock import MagicMock, Mock

import pytest
import requests

from tkdl import cache, http
from tkdl.breaker import Breaker
from tkdl.cli import parser
from tkdl.config import load
from tkdl.models import Error, ProviderError
from tkdl.naming import slug, stem
from tkdl.providers import REGISTRY, tiktokio, tikwm
from tkdl.resolver import resolve

URL = "https://www.tiktok.com/@demo/video/123"


@pytest.mark.parametrize(
    "url",
    [
        URL,
        URL + "?is_from_webapp=1",
        "tiktok.com/@demo/video/123/",
        "http://m.tiktok.com/@demo/video/123#x",
    ],
)
def test_url(url):
    assert resolve(url) == (URL, "123", "video")


@pytest.mark.parametrize(
    "url",
    [
        "",
        URL + "bad",
        "https://tiktok.com@evil.com/@demo/video/123",
        "tiktok.com.fake/@demo/video/123",
        "https://[",
        "vm.tiktok.com/@demo/video/123",
    ],
)
def test_invalid(url):
    with pytest.raises(Error) as exc:
        resolve(url)
    assert exc.value.code == "E_INPUT"


@pytest.mark.parametrize(
    "short", ["vm.tiktok.com/abc", "vt.tiktok.com/abc/", "www.tiktok.com/t/abc"]
)
def test_redirect(short, monkeypatch):
    r = MagicMock(is_redirect=True, headers={"Location": URL + "?foo"})
    r.__enter__.return_value = r
    monkeypatch.setattr("tkdl.resolver.request", lambda *a, **kw: r)
    assert resolve(short) == (URL, "123", "video")
    r.headers["Location"] = "https://example.org/"
    with pytest.raises(Error) as exc:
        resolve(short)
    assert exc.value.code == "E_RESOLVE"


def test_photo_url(monkeypatch):
    url = URL.replace("/video/", "/photo/")
    assert resolve(url + "?tracking=1") == (url, "123", "photo")
    response = MagicMock(is_redirect=True, headers={"Location": url})
    response.__enter__.return_value = response
    monkeypatch.setattr("tkdl.resolver.request", lambda *a, **kw: response)
    assert resolve("vt.tiktok.com/abc") == (url, "123", "photo")


def test_tikwm(fixture):
    payload = json.loads(fixture("tikwm_success.json"))
    m = tikwm.parse(payload)
    assert m.duration_s == 0 and m.pick().url.endswith("/video")
    assert m.pick(hd=True).kind == "mp4_hd"
    assert m.pick(watermark=True).kind == "mp4_wm"
    payload["data"]["hdplay"] = "/video"
    assert tikwm.parse(payload).pick(hd=True).kind == "mp4_nowm"
    with pytest.raises(ProviderError) as exc:
        tikwm.parse(json.loads(fixture("tikwm_private.json")))
    assert exc.value.code == "E_PRIVATE"


def test_tiktokio(fixture):
    html = fixture("tiktokio_success.html").replace("https://example.org/", "/")
    m = tiktokio.parse(html, URL)
    assert m.author == "demo" and m.duration_s is None
    assert m.cover_url == "https://tiktokio.com/1"
    assert m.pick(hd=True).url.endswith("/3")
    assert m.audio_url.endswith("/5")
    for bad in [html.replace("download-links", "links"), fixture("tiktokio_error.html"), "ok"]:
        with pytest.raises(ProviderError):
            tiktokio.parse(bad, URL)


def test_slug(fixture):
    assert slug("🦊 Café  /..\\test") == "Cafe_test"
    assert len(slug("a" * 100)) == 60
    payload = json.loads(fixture("tikwm_success.json"))
    for title in ("🦊你好", "NUL", "../"):
        payload["data"]["title"] = title
        assert stem(tikwm.parse(payload), "title") == "demo-123"


def test_breaker():
    now = 1000
    with closing(cache.connect()) as db:
        b = Breaker(db, lambda: now)
        for code in ("E_INPUT", "E_PRIVATE", "E_NOT_FOUND"):
            b.finish("p", code)
        for i in range(3):
            assert b.claim("p")
            b.finish("p", "E_PROVIDER")
        assert not b.available("p")
    with closing(cache.connect()) as db:
        b = Breaker(db, lambda: now)
        assert not b.claim("p")
        now += 300
        assert b.state("p") == "half_open" and b.claim("p") and not b.claim("p")
        b.finish("p", "E_PROVIDER")
        assert not b.claim("p")
        now += 300
        assert b.claim("p")
        b.finish("p")
        assert b.state("p") == "closed"


def test_retry(monkeypatch):
    sleep = Mock()
    monkeypatch.setattr(http.time, "sleep", sleep)
    request = Mock(
        side_effect=[
            requests.Timeout(),
            Mock(status_code=429, headers={"Retry-After": "7"}),
            Mock(status_code=200),
        ]
    )
    monkeypatch.setattr(requests, "request", request)
    assert http.request(URL, 60).status_code == 200
    assert [c.args[0] for c in sleep.call_args_list] == [1, 7]
    request.side_effect = [Mock(status_code=500, headers={}) for _ in range(3)]
    with pytest.raises(ProviderError):
        http.request(URL, 60)
    assert request.call_count == 6


def test_config(tmp_path, monkeypatch):
    path = tmp_path / ".config/tkdl/config.toml"
    path.parent.mkdir(parents=True)
    path.write_text('name_pattern="title"\nmax_bytes=560')
    args = parser().parse_args([URL])
    assert load(args).name_pattern == "title"
    monkeypatch.setenv("TKDL_NAME_PATTERN", "id")
    assert load(args).name_pattern == "id"
    args.name = "title"
    assert load(args).name_pattern == "title" and load(args).max_bytes == 560


@pytest.mark.live
@pytest.mark.parametrize("provider", REGISTRY.values())
def test_live(provider):
    url = "https://www.tiktok.com/@scout2015/video/6718335390845095173"
    m = provider().fetch(url)
    assert m.id == url.split("/")[-1] and m.pick() and m.audio_url


def test_shared_rate_limit(monkeypatch):
    now = 1000

    def sleep(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(http.time, "time", lambda: now)
    monkeypatch.setattr(http.time, "sleep", sleep)
    with closing(cache.connect()) as first, closing(cache.connect()) as second:
        http.throttle("tikwm", db=first)
        http.throttle("tikwm", db=second)
        assert now == 1001
        http.throttle("tiktokio", db=second)
        http.throttle("tiktokio", db=first)
        assert now == 1003
        http.throttle("tikwm", 7, first)
        http.throttle("tikwm", db=second)
        assert now == 1010
