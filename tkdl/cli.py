import argparse
import sqlite3
import sys

from .config import load
from .download import run
from .models import Error
from .output import emit


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Error("E_INPUT", message + ". Lihat tkdl --help.")


def parser():
    p = Parser(prog="tkdl", description="Sift | Simpan video atau audio TikTok secara lokal.")
    p.add_argument("url", nargs="?", help="URL video TikTok")
    p.add_argument("-f", "--format", choices=["mp4", "mp3"], default="mp4")
    p.add_argument("--hd", action="store_true", help="Utamakan HD")
    p.add_argument("--wm", action="store_true", help="Pilih video dengan watermark")
    p.add_argument("-o", "--output", help="Folder tujuan")
    p.add_argument("--name", choices=["id", "title"])
    p.add_argument("--title", action="store_const", dest="name", const="title")
    p.add_argument("--provider", choices=["auto", "tikwm", "tiktokio"], default="auto")
    p.add_argument("--json", action="store_true", help="Keluarkan JSON per baris")
    p.add_argument("--no-cache", action="store_true", help="Lewati cache metadata")
    p.add_argument("--save-meta", action="store_true", help="Simpan metadata JSON")
    p.add_argument("--dry-run", action="store_true", help="Periksa tanpa menulis file")
    p.add_argument("-q", "--quiet", action="store_true")
    p.add_argument("--web", action="store_true", help="Jalankan antarmuka lokal")
    return p


def execute(args):
    try:
        if not args.url:
            raise Error("E_INPUT", "Masukkan URL video TikTok.")
        return run(args, load(args)), 0
    except Error as e:
        return dict(error=e.code, message=str(e)), e.status
    except (OSError, sqlite3.Error) as e:
        return dict(error="E_IO", message=f"Periksa folder, izin dan ruang disk ({e})."), 4


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parser().parse_args(argv)
        if args.web:
            from .web import serve

            return serve(args)
        result, status = execute(args)
        emit(result, args.json, args.quiet)
        return status
    except Error as e:
        emit(dict(error=e.code, message=str(e)), "--json" in argv, False)
        return e.status
    except KeyboardInterrupt:
        return 130
