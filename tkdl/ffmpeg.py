import shutil
import subprocess

from .models import Error


def locate(path):
    found = shutil.which(path)
    if path == "ffmpeg" and not found:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe

            found = shutil.which(get_ffmpeg_exe())
        except (ImportError, RuntimeError, OSError):
            pass
    if not found:
        raise Error(
            "E_FFMPEG",
            "Pasang FFmpeg (winget install Gyan.FFmpeg, brew install ffmpeg atau apt install ffmpeg) atau atur TKDL_FFMPEG_PATH.",
        )
    return found


def convert(binary, src, dst):
    with src.open("rb") as stream:
        media_format = "mov" if stream.read(8)[4:] == b"ftyp" else "mp3"
    try:
        subprocess.run(
            [
                binary,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-protocol_whitelist",
                "file",
                "-f",
                media_format,
                "-i",
                str(src),
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "192k",
                "-f",
                "mp3",
                str(dst),
            ],
            check=True,
            capture_output=True,
            timeout=600,
        )
        if not dst.stat().st_size:
            raise OSError()
    except (OSError, subprocess.SubprocessError) as e:
        raise Error(
            "E_FFMPEG", "Konversi gagal. Periksa FFmpeg dengan libmp3lame dan trek audio video."
        ) from e
