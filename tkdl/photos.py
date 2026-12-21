import re
import shutil
import warnings
import zipfile
from dataclasses import replace

from PIL import Image

from . import ffmpeg
from .models import Error
from .output import Progress

FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
SELECTION_MAX_LENGTH = 2048


def selection_error(message, total=None):
    if total is not None:
        message += f" Tersedia {total} foto."
    error = Error("E_SELECTION", message)
    if total is not None:
        error.photo_total = total
    return error


def normalize_indices(values, limit):
    if not isinstance(values, (list, tuple)) or not values or len(values) > limit:
        raise selection_error("Pilih minimal satu foto dalam batas max_photos.")
    if any(type(index) is not int or index <= 0 for index in values):
        raise selection_error("Nomor foto harus bilangan bulat positif.")
    return tuple(sorted(set(values)))


def parse_selection(value, limit):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return normalize_indices(value, limit)
    if not isinstance(value, str) or len(value) > SELECTION_MAX_LENGTH:
        raise Error("E_INPUT", "Daftar --photos terlalu panjang atau tidak valid.")
    if value.strip().lower() == "all":
        return "all"
    tokens = value.split(",")
    if len(tokens) > limit:
        raise selection_error("Jumlah pilihan melebihi max_photos.")
    indices = set()
    for token in tokens:
        match = re.fullmatch(r"\s*([0-9]+)\s*(?:-\s*([0-9]+)\s*)?", token, re.ASCII)
        if not match:
            raise Error("E_INPUT", "Gunakan --photos all, 1, atau 1,3,5-7.")
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if first <= 0 or last < first:
            raise Error("E_INPUT", "Nomor dan rentang foto harus positif dan berurutan.")
        if last - first + 1 > limit:
            raise selection_error("Rentang foto melebihi max_photos.")
        indices.update(range(first, last + 1))
        if len(indices) > limit:
            raise selection_error("Jumlah pilihan melebihi max_photos.")
    return tuple(sorted(indices))


def select_photos(meta, selection, max_photos):
    total = len(meta.photos)
    if total > max_photos:
        raise Error("E_IO", f"Jumlah foto sumber ({total}) melebihi max_photos.")
    if selection is None or selection == "all":
        return list(meta.photos)
    try:
        indices = normalize_indices(selection, max_photos)
    except Error as e:
        raise selection_error(str(e), total) from e
    if indices[-1] > total:
        raise selection_error("Nomor foto di luar galeri.", total)
    return [meta.photos[index - 1] for index in indices]


def prepare_selection(meta, cfg, args):
    selected = select_photos(meta, args.photo_selection, cfg.max_photos)
    args.selected_photos = [photo.index for photo in selected]
    if args.photo_output is None:
        args.photo_output = (
            "file"
            if args.photo_selection is not None and len(selected) == 1 and not args.with_audio
            else "folder"
        )
    if args.photo_output == "file" and (len(selected) != 1 or args.with_audio):
        raise Error("E_FORMAT", "Output file memerlukan satu foto tanpa soundtrack.")
    validate_album(meta, cfg, args)
    return selected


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


def stage(meta, folder, cfg, args, transfer, file_info, *, selected=None):
    validate_album(meta, cfg, args)
    binary = ffmpeg.locate(cfg.ffmpeg_path) if args.with_audio else None
    files = []
    remaining = cfg.max_bytes
    for photo in meta.photos if selected is None else selected:
        part = folder / "photo.part"
        try:
            transfer(
                photo.url, part, replace(cfg, max_bytes=remaining), Progress(args.quiet), image=True
            )
            extension, width, height = verify(part, cfg.max_image_pixels)
            path = folder / f"{photo.index:03d}.{extension}"
            part.rename(path)
            info = file_info(path) | {
                "role": "photo",
                "index": photo.index,
                "width": width,
                "height": height,
                "extension": extension,
            }
        except Error as e:
            raise Error(e.code, f"Foto {photo.index}: {e}") from e
        except OSError as e:
            raise Error(
                "E_IO", f"Foto {photo.index}: gagal menyimpan atau memeriksa gambar."
            ) from e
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
