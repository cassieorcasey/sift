from .. import cache
from ..breaker import Breaker
from ..models import ProviderError
from .tiktokio import TikTokio
from .tikwm import TikWM

REGISTRY = {p.name: p for p in (TikWM, TikTokio)}


def names_for(cfg, args):
    return (args.provider,) if args.provider != "auto" else cfg.providers_enabled


def fetch_one(db, url, video_id, cfg, args, name, *, refresh=False):
    breaker = Breaker(db)
    forced = args.provider != "auto"
    if not args.no_cache and not refresh and (forced or breaker.state(name) == "closed"):
        meta = cache.get(db, video_id, cfg.cache_ttl_hours, name)
        if meta:
            return meta
    if not forced and not breaker.claim(name):
        raise ProviderError("E_PROVIDERS_DOWN", f"{name} ditangguhkan. Coba lagi dalam 5 menit.")
    provider = REGISTRY[name](cfg.timeout_read, breaker)
    try:
        meta = provider.fetch(url)
        if meta.id != video_id or meta.provider != name:
            raise ProviderError("E_PROVIDER", "ID atau provider postingan berbeda.")
    except ProviderError as e:
        breaker.finish(name, e.code)
        raise
    breaker.finish(name)
    if not args.no_cache:
        cache.put(db, meta)
    return meta
