import argparse
import sqlite3
import sys
from contextlib import closing

from . import cache, history, preview
from .config import load
from .download import run
from .models import Error
from .output import emit


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Error("E_INPUT", message + ". Lihat tkdl --help.")

    def parse_args(self, args=None, namespace=None):
        options = super().parse_args(args, namespace)
        options.download_explicit = any(
            getattr(options, key) is not None
            for key in (
                "format",
                "quality",
                "reference",
                "photo_output",
                "photo_selection",
                "output",
                "name",
                "provider",
                "duplicate",
            )
        ) or any(
            getattr(options, key)
            for key in ("hd", "require_original", "wm", "with_audio", "no_cache", "save_meta")
        )
        options.publication_explicit = any(
            getattr(options, key) is not None
            for key in (
                "format",
                "quality",
                "reference",
                "photo_output",
                "photo_selection",
                "name",
                "provider",
                "duplicate",
                "resume",
            )
        ) or any(
            getattr(options, key)
            for key in (
                "hd",
                "require_original",
                "wm",
                "with_audio",
                "no_cache",
                "save_meta",
                "audit",
            )
        )
        options.download_explicit |= options.publication_explicit
        options.format = options.format or "auto"
        options.provider = options.provider or "auto"
        options.duplicate = options.duplicate or "auto"
        return options


def parser():
    p = Parser(prog="tkdl", description="Sift | Simpan foto, video atau audio TikTok secara lokal.")
    p.add_argument("url", nargs="?", help="URL postingan TikTok")
    p.add_argument("-f", "--format", choices=["auto", "mp4", "mp3", "photo"])
    p.add_argument("--quality", choices=["standard", "hd", "best", "source"])
    p.add_argument("--reference", help="File video asli lokal untuk Source")
    p.add_argument("--require-original", action="store_true", help="Wajib cocok SHA-256 referensi")
    p.add_argument("--hd", action="store_true", help="Utamakan HD")
    p.add_argument("--wm", action="store_true", help="Pilih video dengan watermark")
    p.add_argument("--photo-output", choices=["file", "folder", "zip"])
    p.add_argument(
        "--photos", dest="photo_selection", help="Pilih indeks foto, misalnya 1,3,5-7 atau all"
    )
    p.add_argument("--with-audio", action="store_true", help="Sertakan soundtrack foto")
    p.add_argument("-o", "--output", help="Folder tujuan")
    p.add_argument("--name", choices=["id", "title"])
    p.add_argument("--title", action="store_const", dest="name", const="title")
    p.add_argument("--provider", choices=["auto", "tikwm", "tiktokio"])
    p.add_argument(
        "--duplicate",
        choices=["auto", "reuse", "keep"],
        help="Kebijakan hasil identik (default: auto)",
    )
    p.add_argument("--json", action="store_true", help="Keluarkan JSON per baris")
    p.add_argument("--no-cache", action="store_true", help="Lewati cache metadata")
    p.add_argument("--save-meta", action="store_true", help="Simpan metadata JSON")
    operations = p.add_mutually_exclusive_group()
    operations.add_argument("--dry-run", action="store_true", help="Periksa tanpa menulis file")
    operations.add_argument("--history", action="store_true", help="Tampilkan riwayat unduhan")
    operations.add_argument("--preview", action="store_true", help="Tampilkan metadata postingan")
    operations.add_argument("--compare", action="store_true", help="Bandingkan kandidat Source")
    operations.add_argument("--choose", metavar="COMPARISON_ID", help="Publikasikan pilihan")
    operations.add_argument("--cancel-comparison", metavar="COMPARISON_ID", help="Batalkan sesi")
    p.add_argument("--candidate", help="ID kandidat untuk --choose")
    p.add_argument("--audit", action="store_true", help="Audit frame mendalam MP4")
    resume_group = p.add_mutually_exclusive_group()
    resume_group.add_argument("--resume", dest="resume", action="store_true", default=None)
    resume_group.add_argument("--no-resume", dest="resume", action="store_false")
    operations.add_argument("--web", action="store_true", help="Jalankan antarmuka lokal")
    p.add_argument("--history-id", type=int, help="Detail ID riwayat")
    p.add_argument("--search", help="Cari judul, kreator, ID atau nama file")
    p.add_argument("--history-format", choices=history.FORMATS)
    p.add_argument("--limit", type=int)
    p.add_argument("--offset", type=int)
    p.add_argument("--verify", action="store_true", help="Verifikasi hash detail riwayat")
    p.add_argument("-q", "--quiet", action="store_true")
    return p


def validate_operation(args):
    list_options = any(
        getattr(args, key) is not None for key in ("search", "history_format", "limit", "offset")
    )
    if args.choose or args.cancel_comparison:
        from .comparison import CANDIDATE_ID, SESSION_ID

        if not SESSION_ID.fullmatch(args.choose or args.cancel_comparison) or (
            args.choose and (not args.candidate or not CANDIDATE_ID.fullmatch(args.candidate))
        ):
            raise Error("E_INPUT", "ID sesi atau kandidat tidak valid.")
        if args.url or args.publication_explicit or bool(args.candidate) != bool(args.choose):
            raise Error("E_INPUT", "Pilih sesi dengan ID kandidat dan root output saja.")
    elif args.candidate:
        raise Error("E_INPUT", "--candidate memerlukan --choose.")
    if args.compare and (
        args.quality not in (None, "source")
        or args.hd
        or args.format not in ("auto", "mp4")
        or args.photo_selection is not None
    ):
        raise Error("E_INPUT", "Comparison hanya menerima MP4 Source.")
    if args.web and (args.reference is not None or args.require_original):
        raise Error("E_INPUT", "Referensi hanya tersedia lewat CLI.")
    if args.history:
        if args.url is not None or args.download_explicit:
            raise Error("E_INPUT", "History tidak menerima URL atau opsi unduhan.")
        if args.history_id is not None and list_options:
            raise Error("E_INPUT", "Detail history tidak menerima filter atau pagination.")
        if args.verify and args.history_id is None:
            raise Error("E_INPUT", "--verify memerlukan --history-id.")
    elif list_options or args.history_id is not None or args.verify:
        raise Error("E_INPUT", "Opsi riwayat memerlukan --history.")


def execute(args):
    try:
        validate_operation(args)
        if args.history:
            with closing(cache.connect()) as db:
                if args.history_id is not None:
                    return history.detail(db, args.history_id, args.verify), 0
                return history.list_entries(
                    db, args.search, args.history_format, args.limit, args.offset
                ), 0
        if args.choose or args.cancel_comparison:
            from .comparison import operate

            return operate(load(args), args.choose or args.cancel_comparison, args.candidate), 0
        if not args.url:
            raise Error("E_INPUT", "Masukkan URL postingan TikTok.")
        if args.preview:
            return preview.run(
                args,
                load(args),
                thumbnail=getattr(args, "thumbnail", False),
                gallery_registry=getattr(args, "gallery_registry", None),
            ), 0
        return run(args, load(args)), 0
    except Error as e:
        result = dict(error="E_PROVIDER" if e.code == "E_EXPIRED" else e.code, message=str(e))
        if e.code == "E_INTEGRITY":
            result["integrity_status"] = "failed"
        if hasattr(e, "path"):
            result["path"] = str(e.path)
        if hasattr(e, "photo_total"):
            result["photo_total"] = e.photo_total
        if hasattr(e, "warnings"):
            result["warnings"] = e.warnings
        if hasattr(e, "transfer"):
            result["transfer"] = e.transfer
        return result, e.status
    except (OSError, sqlite3.Error) as e:
        return dict(error="E_IO", message=f"Periksa folder, izin dan ruang disk ({e})."), 4


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parser().parse_args(argv)
        validate_operation(args)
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
