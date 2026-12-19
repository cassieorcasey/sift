from .. import cache
from ..breaker import Breaker
from ..models import ProviderError
from .tiktokio import TikTokio
from .tikwm import TikWM

REGISTRY = {p.name: p for p in (TikWM, TikTokio)}


def fetch(db, url, video_id, cfg, args):
    forced = args.provider != "auto"
    names = (args.provider,) if forced else cfg.providers_enabled
    if not args.no_cache:
        meta = cache.get(db, video_id, cfg.cache_ttl_hours)
        if meta and meta.provider in names and (not args.wm or meta.pick(watermark=True)):
            return meta
    breaker = Breaker(db)
    errors = []
    for name in names:
        provider = REGISTRY[name](cfg.timeout_read, breaker)
        if not forced and not breaker.claim(name):
            continue
        try:
            meta = provider.fetch(url)
            if meta.id != video_id:
                raise ProviderError("E_PROVIDER", "ID video berbeda.")
        except ProviderError as e:
            breaker.finish(name, e.code)
            errors.append((e.code, f"{name} ({e})"))
            if e.code in {"E_PRIVATE", "E_GEO", "E_INPUT", "E_NOT_FOUND"}:
                break
            continue
        breaker.finish(name)
        if args.wm and not meta.pick(watermark=True):
            errors.append(("E_PROVIDER", f"{name} tidak menyediakan watermark"))
            continue
        if not args.no_cache:
            cache.put(db, meta)
        return meta
    if not errors:
        raise ProviderError(
            "E_PROVIDERS_DOWN", f"{', '.join(names)} ditangguhkan. Coba lagi dalam 5 menit."
        )
    raise ProviderError(
        errors[-1][0],
        ", ".join(msg for _, msg in errors) + ". Periksa URL publik atau coba lagi nanti.",
    )
