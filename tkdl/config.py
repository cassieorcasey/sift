import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .models import Error


@dataclass(frozen=True)
class Config:
    output_dir: Path = Path.home() / "Downloads" / "tkdl"
    name_pattern: str = "id"
    max_bytes: int = 500_000_000
    timeout_read: int = 60
    cache_ttl_hours: int = 6
    providers_enabled: tuple = ("tikwm", "tiktokio")
    ffmpeg_path: str = "ffmpeg"


def load(args):
    path = Path.home() / ".config/tkdl/config.toml"
    try:
        data = tomllib.loads(path.read_text("utf-8-sig")) if path.exists() else {}
        defaults = Config()

        def get(key):
            return os.getenv("TKDL_" + key.upper(), data.get(key, getattr(defaults, key)))

        output = args.output or os.getenv("TKDL_OUTPUT") or get("output_dir")
        name = args.name or get("name_pattern")
        providers = get("providers_enabled")
        if isinstance(providers, str):
            providers = [n.strip() for n in providers.split(",")]
        if (
            not isinstance(providers, (list, tuple))
            or not providers
            or any(p not in defaults.providers_enabled for p in providers)
        ):
            raise ValueError("providers_enabled")
        if (
            name not in ("id", "title")
            or not isinstance(get("ffmpeg_path"), str)
            or not get("ffmpeg_path")
        ):
            raise ValueError("name_pattern / ffmpeg_path")
        numbers = [int(str(get(k))) for k in ("max_bytes", "timeout_read", "cache_ttl_hours")]
        if min(numbers[:2]) <= 0 or numbers[2] < 0:
            raise ValueError("batas ukuran, timeout atau TTL")
        return Config(
            Path(output).expanduser(),
            name,
            *numbers,
            tuple(dict.fromkeys(providers)),
            os.path.expanduser(get("ffmpeg_path")),
        )
    except (ValueError, TypeError, RuntimeError) as e:
        raise Error("E_INPUT", f"Periksa konfigurasi TKDL dan {path} ({e}).") from e
