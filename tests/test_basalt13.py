import hashlib
import io
import json
import zipfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest
import requests
from PIL import Image
from test_download import URL, response
from test_update import PHOTO_URL, args

from tkdl import cache, download, gallery, history, photos, preview
from tkdl.cli import execute, parser
from tkdl.models import Error, MediaMeta, Photo, ProviderError
from tkdl.providers import tiktokio, tikwm
from tkdl.web import Handler, ThreadingHTTPServer


@pytest.fixture
def album(monkeypatch):
    data = {}
    items = []
    for index in range(1, 8):
        format = ("JPEG", "PNG", "WEBP")[(index - 1) % 3]
        stream = io.BytesIO()
        Image.new("RGB", (16 + index, 24 + index), (index * 25, 40, 110)).save(stream, format)
        key = f"https://example.org/photo-{index}"
        data[key] = stream.getvalue()
        items.append(Photo(index, key))
    audio = "https://example.org/audio"
    data[audio] = b"ID3album"
    meta = MediaMeta("123", "Seven photos", "demo", None, None, [], audio, "tikwm", "photo", items)
    first = Mock(return_value=meta)
    second = Mock(return_value=replace(meta, provider="tiktokio"))
    cdn = Mock(side_effect=lambda url, *a, **kw: response(body=data[url]))
    monkeypatch.setattr(tikwm.TikWM, "fetch", first)
    monkeypatch.setattr(tiktokio.TikTokio, "fetch", second)
    monkeypatch.setattr(download, "request", cdn)
    monkeypatch.setattr(download.ffmpeg, "locate", lambda _: "ffmpeg")
    monkeypatch.setattr(
        download.ffmpeg, "convert", lambda _, src, dst: dst.write_bytes(b"ID3converted")
    )
    return first, second, cdn, data


def run(*flags, url=PHOTO_URL):
    result, status = execute(args(*flags, url=url))
    assert status == 0, result
    return result


def history_entry(result, verify=False):
    with closing(cache.connect()) as db:
        return history.detail(db, result["history_id"], verify)


def history_count():
    with closing(cache.connect()) as db:
        return history.list_entries(db)["total"]


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1", (1,)),
        ("1,3,5-7", (1, 3, 5, 6, 7)),
        ("3, 1,3", (1, 3)),
        (" 1 , 2 - 4 ", (1, 2, 3, 4)),
        ("all", "all"),
        ("ALL", "all"),
    ],
)
def test_parse_selection(value, expected):
    assert photos.parse_selection(value, 100) == expected


@pytest.mark.parametrize(
    "value", ["", " ", "0", "-1", "5-2", "1.5", "all,2", "1,", "1-999999", "a", "1,,2", "9" * 2049]
)
def test_invalid_selection(value):
    with pytest.raises(Error) as exc:
        photos.parse_selection(value, 100)
    assert exc.value.status == 2


def test_selection_exact_folder(album):
    _, fallback, cdn, data = album
    result = run("--photos", "5,1,3,3")
    assert result["photo_output"] == "folder" and result["photo_total"] == 7
    assert result["selected_photos"] == [1, 3, 5] and result["photo_count"] == 3
    assert [f["index"] for f in result["files"]] == [1, 3, 5]
    path = Path(result["path"])
    assert sorted(file.name for file in path.iterdir()) == ["001.jpg", "003.webp", "005.png"]
    assert [c.args[0] for c in cdn.call_args_list] == [
        f"https://example.org/photo-{i}" for i in (1, 3, 5)
    ]
    assert not fallback.called
    for info in result["files"]:
        original = data[f"https://example.org/photo-{info['index']}"]
        assert (path / info["name"]).read_bytes() == original
        assert info["sha256"] == hashlib.sha256(original).hexdigest()
        assert info["width"] == 16 + info["index"]
    entry = history_entry(result, True)
    assert entry["entry"]["selected_photos"] == [1, 3, 5]
    assert entry["entry"]["photo_total"] == 7 and entry["verification"]["status"] == "verified"


@pytest.mark.parametrize("index,extension", [(1, "jpg"), (2, "png"), (3, "webp")])
def test_single_photo_file(album, index, extension):
    result = run("--photos", str(index), "--save-meta")
    path = Path(result["path"])
    assert path.name == f"demo-123-{index:03d}.{extension}"
    assert result["photo_output"] == "file" and result["selected_photos"] == [index]
    info = result["files"][0]
    assert info["name"] == path.name and info["index"] == index and info["extension"] == extension
    assert path.read_bytes() == album[3][f"https://example.org/photo-{index}"]
    assert result["sha256"] == info["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    sidecar = json.loads(path.with_suffix(".json").read_text("utf-8"))
    assert sidecar["selected_photos"] == [index] and sidecar["files"][0]["name"] == path.name
    outcome = history_entry(result, True)
    assert outcome["entry"]["file_status"] == "present"
    assert outcome["verification"]["status"] == "verified"
    assert outcome["entry"]["content_sha256"] == result["sha256"]
    assert run("--photos", str(index), "--save-meta")["history_id"] == result["history_id"]
    kept = run("--photos", str(index), "--save-meta", "--duplicate", "keep")
    assert Path(kept["path"]).name == f"demo-123-{index:03d}-1.{extension}"
    assert result["history_id"] != kept["history_id"]


def test_single_post_and_legacy_defaults(album):
    for provider in album[:2]:
        provider.return_value = replace(
            provider.return_value, photos=provider.return_value.photos[:1]
        )
    old = run()
    assert old["photo_output"] == "folder" and old["selected_photos"] == [1]
    explicit = run("--photos", "all")
    assert explicit["photo_output"] == "file" and Path(explicit["path"]).suffix == ".jpg"
    assert run("--photos", "1", "--photo-output", "folder")["history_id"] == old["history_id"]


def test_selection_zip_soundtrack(album):
    result = run("--photos", "2,4,7", "--photo-output", "zip", "--with-audio", "--save-meta")
    assert result["selected_photos"] == [2, 4, 7] and result["photo_count"] == 3
    with zipfile.ZipFile(result["path"]) as archive:
        assert archive.namelist() == ["002.png", "004.jpg", "007.jpg", "audio.mp3", "metadata.json"]
        assert archive.testzip() is None
        for info in result["files"]:
            if info["role"] == "photo":
                assert (
                    archive.read(info["name"])
                    == album[3][f"https://example.org/photo-{info['index']}"]
                )
            else:
                assert archive.read(info["name"]) == b"ID3converted"
        assert json.loads(archive.read("metadata.json"))["selected_photos"] == [2, 4, 7]
    assert [c.args[0] for c in album[2].call_args_list] == [
        "https://example.org/photo-2",
        "https://example.org/photo-4",
        "https://example.org/photo-7",
        "https://example.org/audio",
    ]
    assert history_entry(result, True)["verification"]["status"] == "verified"
    single_audio = run("--photos", "4", "--with-audio")
    assert single_audio["photo_output"] == "folder"
    assert {p.name for p in Path(single_audio["path"]).iterdir()} == {"004.jpg", "audio.mp3"}


def test_selection_validation_and_no_transfer(album, monkeypatch):
    result, status = execute(args("--photos", "8", url=PHOTO_URL))
    assert status == 2 and result["error"] == "E_SELECTION" and result["photo_total"] == 7
    for flags in [
        ("--photos", "1,2", "--photo-output", "file"),
        ("--photos", "1", "--photo-output", "file", "--with-audio"),
    ]:
        result, status = execute(args(*flags, url=PHOTO_URL))
        assert status == 2 and result["error"] == "E_FORMAT"
    assert execute(args("--photos", "1", "-f", "mp3", url=PHOTO_URL))[0]["error"] == "E_INPUT"
    monkeypatch.setenv("TKDL_MAX_PHOTOS", "6")
    assert execute(args("--photos", "1", url=PHOTO_URL))[0]["error"] == "E_IO"
    assert not album[2].called and not album[1].called


def test_video_rejects_selection(monkeypatch):
    meta = MediaMeta(
        "123",
        "Video",
        "demo",
        0,
        None,
        [download.Variant("mp4_nowm", "https://example.org/video")],
        None,
        "tikwm",
    )
    monkeypatch.setattr(tikwm.TikWM, "fetch", lambda *a: meta)
    result, status = execute(args("--photos", "1", url=URL))
    assert result["error"] == "E_INPUT" and status == 2
    result, status = execute(args("-f", "photo", "--photos", "1", url=URL))
    assert result["error"] == "E_INPUT" and status == 2


def test_selected_failure_does_not_fallback(album, tmp_path):
    _, second, cdn, data = album
    cdn.side_effect = [response(body=data["https://example.org/photo-1"]), response(body=b"<html>")]
    result, status = execute(args("--photos", "1,3,5", url=PHOTO_URL))
    assert status == 4 and "Foto 3" in result["message"]
    assert cdn.call_count == 2 and not second.called and history_count() == 0
    assert not list((tmp_path / "out").iterdir())


def test_stale_refresh_and_identical_retry(album, tmp_path):
    first, other, cdn, data = album
    original = first.return_value
    changed = replace(
        original,
        photos=[
            replace(original.photos[0], url="https://example.org/changed"),
            *original.photos[1:],
        ],
    )
    first.side_effect = [original, changed]
    cdn.side_effect = [response(403)]
    result, status = execute(args("--photos", "1,3", url=PHOTO_URL))
    assert status == 3 and result["error"] == "E_GALLERY_STALE"
    assert cdn.call_count == 1 and not other.called and history_count() == 0
    first.side_effect = [original, original]
    cdn.side_effect = [
        response(404),
        response(body=data["https://example.org/photo-1"]),
        response(body=data["https://example.org/photo-3"]),
    ]
    result = run("--photos", "1,3", "--no-cache")
    assert result["selected_photos"] == [1, 3]
    assert not any(p.name.startswith(".tkdl-") for p in (tmp_path / "out").iterdir())


def test_duplicate_selection_identity(album):
    first = run("--photos", "1,3")
    duplicate = run("--photos", "3,1,3")
    assert (
        duplicate["history_id"] == first["history_id"]
        and duplicate["duplicate_reason"] == "content_identical"
    )
    calls = album[2].call_count
    assert run("--photos", "1,3", "--duplicate", "reuse")["history_id"] == first["history_id"]
    assert album[2].call_count == calls
    # Different slides have identical bytes, but retain their source identity.
    album[3]["https://example.org/photo-2"] = album[3]["https://example.org/photo-1"]
    album[3]["https://example.org/photo-4"] = album[3]["https://example.org/photo-3"]
    one = run("--photos", "1")
    another_one = run("--photos", "2")
    assert one["sha256"] == another_one["sha256"]
    assert one["history_id"] != another_one["history_id"]
    different = run("--photos", "2,4")
    assert different["download_status"] == "downloaded" and different["selected_photos"] == [2, 4]
    assert run("--photos", "1,3", "--photo-output", "zip")["download_status"] == "downloaded"
    album[0].side_effect = ProviderError("E_PROVIDER", "offline")
    new_provider = run("--photos", "1,3", "--no-cache", "--duplicate", "reuse")
    assert (
        new_provider["download_status"] == "downloaded" and new_provider["provider"] == "tiktokio"
    )


@pytest.mark.parametrize("shape", ["folder", "zip"])
def test_basalt12_album_inference_and_subset(album, shape):
    full = run("--photo-output", shape)
    with closing(cache.connect()) as db, db:
        old = history.detail(db, full["history_id"])["entry"]
        options = old["options"]
        snapshot = old["result"]
        options.pop("selected_photos")
        snapshot.pop("photo_total")
        snapshot.pop("selected_photos")
        for item in snapshot["files"]:
            item.pop("index", None)
            item.pop("extension", None)
        db.execute(
            "UPDATE history_entries SET options_json=?,result_json=? WHERE id=?",
            (json.dumps(options), json.dumps(snapshot), full["history_id"]),
        )
    entry = history_entry(full)["entry"]
    assert entry["selected_photos"] == list(range(1, 8)) and entry["selection_inferred"]
    calls = album[2].call_count
    assert (
        run("--photos", "all", "--photo-output", shape, "--duplicate", "reuse")["history_id"]
        == full["history_id"]
    )
    assert album[2].call_count == calls
    assert run("--photos", "1,3", "--photo-output", shape)["history_id"] != full["history_id"]
    with closing(cache.connect()) as db, db:
        db.execute(
            "UPDATE history_files SET relative_name='999.jpg' WHERE entry_id=? AND role='photo' AND relative_name='001.jpg'",
            (full["history_id"],),
        )
    assert history_entry(full)["entry"]["selected_photos"] is None


def test_preview_and_dry_run_selection(album, tmp_path):
    result = run("--photos", "3", "--preview")
    assert (
        result["photo_total"] == 7
        and result["selected_photos"] == [3]
        and len(result["photos"]) == 7
    )
    assert result["photo_output"] == "file" and result["extension_pending"]
    assert Path(result["path"]).name == "demo-123-003"
    result = run("--photos", "3", "--dry-run")
    assert (
        result["selected_photos"] == [3]
        and result["extension_pending"]
        and result["photo_count"] == 1
    )
    assert not album[2].called and not (tmp_path / "out").exists() and history_count() == 0


def test_gallery_registry_snapshot_ttl_and_batch(album):
    now = [0.0]
    registry = gallery.GalleryRegistry(ttl=10, capacity=2, clock=lambda: now[0])
    meta = album[0].return_value
    first = registry.create(PHOTO_URL, meta)
    second = registry.create(PHOTO_URL, meta)
    assert len(first.gallery_id) >= 32 and first.gallery_id != second.gallery_id
    third = registry.create(PHOTO_URL, meta)
    with pytest.raises(Error):
        registry.get(first.gallery_id)
    assert registry.get(third.gallery_id).meta.photos == tuple(meta.photos)
    assert isinstance(third.meta.photos, tuple)
    third.validate(PHOTO_URL, "123", "auto")
    for url, mid, provider in [
        (URL, "123", "auto"),
        (PHOTO_URL, "999", "auto"),
        (PHOTO_URL, "123", "tiktokio"),
    ]:
        with pytest.raises(Error) as exc:
            third.validate(url, mid, provider)
        assert exc.value.code == "E_GALLERY_STALE"
    with registry.thumbnail_batch(third):
        with pytest.raises(Error) as exc:
            with registry.thumbnail_batch(third):
                pass
        assert exc.value.code == "E_BUSY"
    now[0] = 11
    with pytest.raises(Error):
        registry.get(second.gallery_id)
    with pytest.raises(Error):
        gallery.GalleryRegistry().get(third.gallery_id)


def test_snapshot_bound_download_after_registry_expiry(album):
    now = [0.0]
    registry = gallery.GalleryRegistry(ttl=1, clock=lambda: now[0])
    snapshot = registry.create(PHOTO_URL, album[0].return_value)
    bound = registry.get(snapshot.gallery_id)
    now[0] = 2
    with pytest.raises(Error):
        registry.get(snapshot.gallery_id)
    opts = args("--photos", "3", url=PHOTO_URL)
    opts.gallery_snapshot = bound
    result, status = execute(opts)
    assert status == 0 and result["selected_photos"] == [3] and result["provider"] == "tikwm"
    assert not album[0].called and not album[1].called
    assert album[2].call_args.args[0] == "https://example.org/photo-3"


def test_web_gallery_api(album, tmp_path, monkeypatch):
    thumb_calls = Mock(
        side_effect=lambda url, *a, **kw: response(
            body=b"<html>" if url.endswith("-2") else album[3][url]
        )
    )
    monkeypatch.setattr(preview, "media_request", thumb_calls)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.options = parser().parse_args(["--web"])
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with requests.Session() as client:
                client.trust_env = False
                client.headers["Origin"] = base

                def post(endpoint, data):
                    return client.post(base + endpoint, json=data)

                catalog = post("/preview", {"url": PHOTO_URL, "format": "auto"}).json()
                token = catalog["gallery_id"]
                assert catalog["photo_count"] == 7 and len(catalog["photos"]) == 7
                assert "https://example.org" not in json.dumps(catalog)
                assert not thumb_calls.called and not album[2].called
                batch = post("/gallery/thumbnails", {"gallery_id": token, "indices": [1, 2, 3, 4]})
                assert batch.status_code == 200
                assert [p["status"] for p in batch.json()["photos"]] == [
                    "available",
                    "unavailable",
                    "available",
                    "available",
                ]
                assert thumb_calls.call_count == 4 and not album[2].called and history_count() == 0
                assert not (tmp_path / "out").exists()
                for indices in ([True], ["1"], [1.0], [], [1, 2, 3, 4, 5]):
                    assert (
                        post(
                            "/gallery/thumbnails", {"gallery_id": token, "indices": indices}
                        ).status_code
                        == 400
                    )
                assert (
                    post("/gallery/thumbnails", {"gallery_id": token, "indices": [8]}).status_code
                    == 422
                )
                assert (
                    post(
                        "/gallery/thumbnails", {"gallery_id": "unknown", "indices": [1]}
                    ).status_code
                    == 409
                )
                payload = {
                    "url": PHOTO_URL,
                    "format": "photo",
                    "gallery_id": token,
                    "photos": [3, 1, 3],
                    "photo_output": "zip",
                }
                for invalid in (
                    payload | {"gallery_id": "missing"},
                    payload | {"url": PHOTO_URL.replace("/123", "/124")},
                    payload | {"provider": "tiktokio"},
                ):
                    assert post("/download", invalid).status_code == 409
                for invalid in (payload | {"photos": [True]}, payload | {"format": "mp3"}):
                    assert post("/download", invalid).status_code == 400
                assert (
                    post(
                        "/download",
                        {key: value for key, value in payload.items() if key != "photos"},
                    ).status_code
                    == 400
                )
                assert (
                    post(
                        "/download",
                        {key: value for key, value in payload.items() if key != "gallery_id"},
                    ).status_code
                    == 400
                )
                assert post("/download", payload | {"photos": []}).status_code == 422
                assert post("/download", payload | {"photos": [1] * 101}).status_code == 422
                assert post("/download", payload | {"photos": [8]}).json()["photo_total"] == 7
                assert not album[2].called
                result = post("/download", payload).json()
                assert result["selected_photos"] == [1, 3] and result["photo_output"] == "zip"
                assert [call.args[0] for call in album[2].call_args_list] == [
                    "https://example.org/photo-1",
                    "https://example.org/photo-3",
                ]
                related = post("/preview", {"url": PHOTO_URL, "format": "photo"}).json()[
                    "previous_downloads"
                ][0]
                assert related["selected_photos"] == [1, 3] and not related["matches_request"]
                assert related["photo_output"] == "zip"
                old = post("/download", {"url": PHOTO_URL, "format": "photo"}).json()
                assert (
                    old["selected_photos"] == list(range(1, 8)) and old["photo_output"] == "folder"
                )
                assert Handler.workers.acquire(False) and Handler.workers.acquire(False)
                try:
                    assert (
                        post(
                            "/gallery/thumbnails", {"gallery_id": token, "indices": [1]}
                        ).status_code
                        == 429
                    )
                finally:
                    Handler.workers.release()
                    Handler.workers.release()
                client.headers["Origin"] = "https://evil.example"
                assert (
                    post("/gallery/thumbnails", {"gallery_id": token, "indices": [1]}).status_code
                    == 403
                )
        finally:
            server.shutdown()
            worker.join()
