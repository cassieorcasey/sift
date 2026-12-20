import shutil
import warnings
import zipfile
from dataclasses import replace

from PIL import Image

from . import ffmpeg
from .models import Error
from .output import Progress

FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


def verify(path, max_pixels):
    try:
        decoder_limit = Image.MAX_IMAGE_PIXELS or max_pixels
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                width, height = image.size
                extension = FORMATS.get(image.format)
                if (
                    not extension
                    or width <= 0
                    or height <= 0
                    or width * height > min(max_pixels, decoder_limit)
                ):
                    raise ValueError()
                image.verify()
            with Image.open(path) as image:
                image.load()
        return extension, width, height
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as e:
        raise Error("E_IO", "Format, dimensi atau isi gambar tidak valid.") from e


def validate_album(meta, cfg, args):
    if len(meta.photos) > cfg.max_photos:
        raise Error("E_IO", "Jumlah foto melebihi max_photos.")
    if args.with_audio and not meta.audio_url:
        raise Error("E_NO_AUDIO", "Soundtrack album tidak tersedia.")


def stage(meta, folder, cfg, args, transfer, file_info):
    validate_album(meta, cfg, args)
    binary = ffmpeg.locate(cfg.ffmpeg_path) if args.with_audio else None
    files = []
    remaining = cfg.max_bytes
    for photo in meta.photos:
        part = folder / "photo.part"
        transfer(
            photo.url, part, replace(cfg, max_bytes=remaining), Progress(args.quiet), image=True
        )
        extension, width, height = verify(part, cfg.max_image_pixels)
        path = folder / f"{photo.index:03d}.{extension}"
        part.rename(path)
        info = file_info(path) | {"role": "photo", "width": width, "height": height}
        files.append(info)
        remaining -= info["bytes"]
    if binary:
        source = folder / "audio.part"
        transfer(
            meta.audio_url,
            source,
            replace(cfg, max_bytes=remaining),
            Progress(args.quiet),
            audio=True,
        )
        audio = folder / "audio.mp3"
        ffmpeg.convert(binary, source, audio)
        source.unlink()
        info = file_info(audio) | {"role": "audio"}
        if info["bytes"] > remaining:
            raise Error("E_IO", "Ukuran album melebihi max_bytes.")
        files.append(info)
    return files


def make_zip(folder, files, sidecar):
    names = [file["name"] for file in files]
    if sidecar:
        names.append("metadata.json")
    # ZIP_STORED keeps the original bytes of each source file.
    archive = folder / "album.part"
    required = sum((folder / name).stat().st_size for name in names) + 1024 * len(names)
    if shutil.disk_usage(folder).free < required:
        raise Error("E_IO", "Ruang disk tidak cukup untuk ZIP album.")
    try:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as output:
            for name in names:
                output.write(folder / name, name)
        with zipfile.ZipFile(archive) as output:
            if output.testzip() is not None:
                raise Error("E_IO", "CRC arsip album tidak valid.")
    except (OSError, zipfile.BadZipFile) as e:
        raise Error("E_IO", "Gagal membuat atau memverifikasi ZIP album.") from e
    return archive


def incomplete_folders(folder):
    if folder.is_dir():
        return [
            str(path)
            for path in folder.iterdir()
            if path.is_dir() and not path.is_symlink() and (path / ".sift-incomplete").is_file()
        ]
    return []
