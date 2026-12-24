"""Persistent manual Source comparison and exactly-once publication receipts."""

import copy
import hashlib
import re
import secrets
import time
from argparse import Namespace
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from . import audit, cache, download, fidelity, history, workspace
from .models import Error, MediaMeta, Variant
from .naming import stem

SESSION_ID = re.compile(r"[A-Za-z0-9_-]{32}")
CANDIDATE_ID = re.compile(r"c-[0-9a-f]{24}")
PART = re.compile(r"candidate-\d{2}\.mp4\.part")


def stale():
    return Error("E_COMPARISON_STALE", "Sesi atau kandidat tidak lagi dapat digunakan.")


def public(candidate):
    return {k: v for k, v in candidate.items() if k not in ("file_name", "result")}


def cleanup(directory):
    workspace.remove(
        directory,
        [p.name for p in directory.iterdir() if PART.fullmatch(p.name) or p.name == "meta.part"],
    )


def expire(ws, path, manifest, now):
    if manifest and manifest.get("expires_at", 0) <= now:
        if manifest["state"] != "expired":
            cleanup(path)
            manifest.update(state="expired", candidates=[], receipt=None, reserved=0)
            workspace.write(path / "manifest.json", manifest)


def admit(ws, cfg, key, manifest):
    now = time.time()
    with ws.lock("comparison-quota"):
        count = reserved = 0
        for directory in ws.entries("comparisons"):
            try:
                with ws.lock("comparison-" + directory.name, timeout=0):
                    current = workspace.read(directory / "manifest.json")
                    expire(ws, directory, current, now)
            except Error:
                current = workspace.read(directory / "manifest.json")
            if current and current.get("state") in ("ready", "building", "publishing"):
                count += 1
                reserved += current["reserved"]
        budget = min(cfg.comparison_max_bytes, cfg.comparison_root_quota_bytes - reserved)
        if count >= 2 or budget <= 0:
            raise Error("E_BUSY", "Quota comparison penuh. Pilih atau batalkan satu sesi.")
        directory = ws.session("comparisons", key, create=True)
        manifest["reserved"] = budget
        workspace.write(directory / "manifest.json", manifest)
        return directory, budget


def options(args, cfg):
    names = (
        "format",
        "quality",
        "provider",
        "wm",
        "duplicate",
        "save_meta",
        "require_original",
        "reference_sha256",
        "audit",
        "resume",
        "name",
        "photo_output",
        "photo_selection",
        "with_audio",
        "dry_run",
        "quiet",
    )
    return {k: getattr(args, k, None) for k in names} | {
        "name_pattern": cfg.name_pattern,
        "providers_enabled": list(cfg.providers_enabled),
    }


def build(db, url, metas, cfg, args, folder, binary, checked, failures):
    ws = workspace.Workspace(folder)
    ws.reap(cfg)
    key = secrets.token_urlsafe(24)
    while key.startswith("-"):
        key = secrets.token_urlsafe(24)
    manifest = dict(
        schema_version=1,
        comparison_id=key,
        state="building",
        canonical_url=url,
        output_root=str(folder),
        created_at=time.time(),
        expires_at=time.time() + cfg.comparison_ttl_seconds,
        options=options(args, cfg),
        candidates=[],
    )
    rows = manifest["candidates"]
    unique = {}
    seen = {}
    search = fidelity.Search(args.reference_profile)
    reports = {}
    skipped = []
    network = resumed = ranges = restarts = 0
    with ws.lock("comparison-" + key):
        directory, budget = admit(ws, cfg, key, manifest)
        try:
            for meta in metas:
                manifest["media_id"] = meta.id
                refreshed = False
                for _, variant in download.allowed_variants(meta, args):
                    alias = dict(provider=meta.provider, variant=variant.kind)
                    if variant.url in seen:
                        if seen[variant.url]:
                            if alias not in seen[variant.url]["aliases"]:
                                seen[variant.url]["aliases"].append(alias)
                        else:
                            skipped.append(
                                alias
                                | {
                                    "status": "skipped",
                                    "error": "DUPLICATE_FAILED",
                                    "selectable": False,
                                }
                            )
                        continue
                    remaining = budget - sum(c["bytes"] for c in unique.values())
                    if len(unique) >= cfg.comparison_max_candidates or remaining <= 0:
                        skipped.append(
                            alias | {"status": "skipped", "error": "QUOTA", "selectable": False}
                        )
                        continue
                    path = directory / f"candidate-{len(unique) + 1:02d}.mp4.part"
                    seen[variant.url] = None
                    try:
                        try:
                            stats = download.video_transfer(
                                variant.url,
                                path,
                                replace(cfg, max_bytes=min(cfg.max_bytes, remaining)),
                                args,
                                meta,
                                variant.kind,
                                folder,
                            )
                        except Error as e:
                            if e.code != "E_EXPIRED" or refreshed:
                                raise
                            refreshed = True
                            meta = download.refresh(db, url, meta, cfg, args)
                            variant = next(
                                (v for v in meta.variants if v.kind == variant.kind), None
                            )
                            if not variant:
                                raise Error("E_PROVIDER", "Varian tidak tersedia.")
                            stats = download.video_transfer(
                                variant.url,
                                path,
                                replace(cfg, max_bytes=min(cfg.max_bytes, remaining)),
                                args,
                                meta,
                                variant.kind,
                                folder,
                            )
                        network += stats["network_bytes"]
                        resumed += stats["bytes_resumed"]
                        ranges += stats["range_attempts"]
                        restarts += stats["restart_count"]
                        info = history.file_info(path)
                        digest = info["sha256"]
                        if digest in unique:
                            unique[digest]["aliases"].append(alias)
                            seen[variant.url] = unique[digest]
                            path.unlink()
                            continue
                        measured, _ = search.evaluate(binary, path, cfg, meta, variant)
                        profile = search.profiles[digest]
                        frame = (
                            audit.deep(args.audit_binary, path, profile, cfg)
                            if args.audit
                            else None
                        )
                        candidate_id = (
                            "c-" + hashlib.sha256((key + digest).encode()).hexdigest()[:24]
                        )
                        selectable = not args.require_original or digest == args.reference_sha256
                        row = dict(
                            candidate_id=candidate_id,
                            file_name=path.name,
                            sha256=digest,
                            bytes=info["bytes"],
                            aliases=[alias],
                            provider=meta.provider,
                            variant=variant.kind,
                            status="evaluated",
                            selectable=selectable,
                            width=measured.width,
                            height=measured.height,
                            fps=measured.fps,
                            codec=measured.codec,
                            bitrate_bps=measured.bitrate_bps,
                            cadence=profile["video"]["cadence"],
                            duration_s=profile["container"]["duration_s"],
                            audio_stream_count=len(profile["audio_streams"]),
                            audio_streams=profile["audio_streams"],
                            original_status=(
                                "original_matched"
                                if args.reference_profile and digest == args.reference_sha256
                                else "original_mismatch"
                                if args.reference_profile
                                else "not_checked"
                            ),
                            fidelity_scan_status=profile["video"]["scan_status"],
                            frame_integrity_status=frame["status"] if frame else "not_run",
                            av_sync_status=profile["av_sync"]["status"],
                            timeline=profile["video"]["timing"],
                            frame_integrity=frame or {"status": "not_run"},
                            av_sync=profile["av_sync"],
                            transfer=stats,
                        )
                        result = download.result_for(url, meta, args, variant.kind)
                        result.update(download.quality_fields(args, "verified", measured, 1, 1))
                        audit.fields(result, profile, frame)
                        reports[digest] = (result, search.rows[-1], search.scores[-1])
                        rows.append(row)
                        seen[variant.url] = unique[digest] = row
                    except Error as e:
                        if e.code == "E_FFMPEG":
                            raise
                        path.unlink(missing_ok=True)
                        failed_transfer = getattr(e, "transfer", None)
                        if failed_transfer:
                            network += failed_transfer["network_bytes"]
                            resumed += failed_transfer["bytes_resumed"]
                            ranges += failed_transfer["range_attempts"]
                            restarts += failed_transfer["restart_count"]
                        failures.append((meta.provider, e))
                        skipped.append(
                            alias | {"status": "failed", "error": e.code, "selectable": False}
                        )
            valid = [c for c in rows if c["selectable"]]
            for c in rows:
                if not c["selectable"]:
                    c["status"] = "ineligible"
            if not valid:
                raise Error(
                    "E_ORIGINAL_UNAVAILABLE" if args.require_original else "E_QUALITY",
                    "Tidak ada kandidat yang dapat dipilih.",
                )
            # Recompute recommendation over only candidates which passed all requested inspection.
            winner = valid[0]
            for c in valid[1:]:
                a, b = reports[c["sha256"]][2], reports[winner["sha256"]][2]
                if fidelity.preferred(a, b, search.ref):
                    winner = c
            rec = winner["candidate_id"]
            recommendation_reason = None
            for c in rows:
                digest = c["sha256"]
                result, selected, score = reports[digest]
                evaluator = copy.copy(search)
                evaluator.rows = [dict(r) for r in search.rows]
                evaluator.selected = evaluator.rows[search.rows.index(selected)]
                evaluator.profile = search.profiles[digest]
                evaluator.best = score
                if not c["selectable"]:
                    continue
                evaluator.report(result, failures, args)
                if c["candidate_id"] == rec:
                    recommendation_reason = result["fidelity"]["selection_reason"]
                result["fidelity"]["selection_reason"] = "Pilihan manual dari kandidat terinspeksi."
                result.update(
                    selection_mode="manual",
                    selected_candidate_id=c["candidate_id"],
                    recommended_candidate_id=rec,
                    aliases=c["aliases"],
                    candidates_checked=len(rows) + len(skipped),
                    candidates_verified=len(rows),
                    providers_checked=checked,
                    transfer=c["transfer"],
                )
                c["result"] = result
            partial = bool(
                failures
                or skipped
                or any(
                    c["fidelity_scan_status"] != "complete"
                    or c["frame_integrity_status"] == "limited"
                    for c in rows
                )
            )
            manifest.update(
                state="ready",
                recommended_id=rec,
                reserved=sum(c["bytes"] for c in rows),
                expires_at=time.time() + cfg.comparison_ttl_seconds,
            )
            workspace.write(directory / "manifest.json", manifest)
            return dict(
                operation="compare",
                comparison_id=key,
                expires_in=cfg.comparison_ttl_seconds,
                video_id=manifest["media_id"],
                canonical_url=url,
                quality_status="partial" if partial else "verified",
                recommended_id=rec,
                recommendation_reason=recommendation_reason,
                candidates=[public(c) for c in rows] + skipped,
                failures=[{"provider": name, "error": e.code} for name, e in failures],
                warnings=["COMPARISON_PARTIAL"] if partial else [],
                transfer=dict(
                    network_bytes=network,
                    bytes_resumed=resumed,
                    range_attempts=ranges,
                    restart_count=restarts,
                ),
            )
        except BaseException:
            cleanup(directory)
            manifest.update(state="failed", candidates=[], reserved=0)
            workspace.write(directory / "manifest.json", manifest)
            raise


def lookup(ws, key):
    if not isinstance(key, str) or not SESSION_ID.fullmatch(key):
        raise Error("E_INPUT", "ID comparison tidak valid.")
    directory = ws.session("comparisons", key) if ws.exists else None
    if not directory:
        raise Error("E_COMPARISON_NOT_FOUND", "Sesi comparison tidak ditemukan.")
    try:
        manifest = workspace.read(directory / "manifest.json")
    except Error:
        raise stale() from None
    if not manifest or (
        manifest.get("schema_version"),
        manifest.get("comparison_id"),
        manifest.get("output_root"),
    ) != (1, key, str(ws.root)):
        raise stale()
    if (
        manifest.get("state")
        not in {"building", "ready", "publishing", "consumed", "expired", "failed"}
        or not isinstance(manifest.get("expires_at"), (float, int))
        or not isinstance(manifest.get("candidates"), list)
    ):
        raise stale()
    if manifest["state"] in ("ready", "publishing"):
        options = manifest.get("options")
        rows = manifest["candidates"]
        if (
            not isinstance(options, dict)
            or options.get("format") != "mp4"
            or options.get("quality") != "source"
            or options.get("duplicate") not in ("auto", "reuse", "keep")
            or not isinstance(manifest.get("media_id"), str)
            or not isinstance(manifest.get("canonical_url"), str)
            or any(
                not isinstance(c, dict)
                or not isinstance(c.get("sha256"), str)
                or not isinstance(c.get("file_name"), str)
                or not isinstance(c.get("candidate_id"), str)
                or type(c.get("bytes")) is not int
                or type(c.get("selectable")) is not bool
                for c in rows
            )
        ):
            raise stale()
    return directory, manifest


def receipt(directory, manifest, choice, result, cfg):
    manifest.update(
        state="consumed",
        receipt=result,
        chosen_id=choice,
        expires_at=time.time() + cfg.comparison_ttl_seconds,
        reserved=0,
        candidates=[],
    )
    workspace.write(directory / "manifest.json", manifest)
    cleanup(directory)
    return result


def recover(db, directory, manifest, choice, cfg):
    intent = manifest.get("intent")
    if not intent:
        return None
    name = intent["name"]
    if Path(name).name != name or name in (".", ".."):
        raise stale()
    target = Path(manifest["output_root"]) / name
    if not workspace.safe(target, missing=True):
        return None
    if history.file_info(target)["sha256"] != intent["sha256"]:
        raise stale()
    for entry in history.candidates(db, manifest["media_id"], "mp4"):
        if (
            entry["output_path"] == str(target)
            and entry["sha256"] == intent["sha256"]
            and history.verify_entry(entry)["status"] == "verified"
        ):
            result = entry["result"] | {"history_id": entry["id"]}
            return receipt(directory, manifest, choice, result, cfg)
    error = Error("E_IO", f"File telah dipublikasikan di {target}; history belum tercatat.")
    error.path = target
    raise error


def operate(cfg, key, choice=None):
    ws = workspace.Workspace(Path(history.output_root(cfg.output_dir)), create=False)
    if not ws.exists:
        raise Error("E_COMPARISON_NOT_FOUND", "Sesi comparison tidak ditemukan.")
    if not isinstance(key, str) or not SESSION_ID.fullmatch(key):
        raise Error("E_INPUT", "ID comparison tidak valid.")
    ws.reap(cfg, skip=("comparisons", key))
    with ws.lock("comparison-" + key):
        directory, manifest = lookup(ws, key)
        expire(ws, directory, manifest, time.time())
        state = manifest["state"]
        if state == "consumed" and choice and choice == manifest["chosen_id"]:
            return manifest["receipt"]
        if state not in ("ready", "publishing"):
            raise stale()
        if choice is None:
            if state != "ready":
                raise stale()
            cleanup(directory)
            manifest.update(state="expired", candidates=[], reserved=0)
            workspace.write(directory / "manifest.json", manifest)
            return dict(operation="cancel_comparison", comparison_id=key, status="cancelled")
        if not isinstance(choice, str) or not CANDIDATE_ID.fullmatch(choice):
            raise Error("E_INPUT", "ID kandidat tidak valid.")
        candidate = next((c for c in manifest["candidates"] if c["candidate_id"] == choice), None)
        if not candidate:
            raise Error("E_COMPARISON_NOT_FOUND", "Kandidat tidak ditemukan.")
        expected_id = "c-" + hashlib.sha256((key + candidate["sha256"]).encode()).hexdigest()[:24]
        if (
            choice != expected_id
            or not re.fullmatch(r"[0-9a-f]{64}", candidate["sha256"])
            or not candidate["selectable"]
            or not PART.fullmatch(candidate["file_name"])
            or not isinstance(candidate.get("result"), dict)
            or candidate["result"].get("video_id") != manifest["media_id"]
            or candidate["result"].get("canonical_url") != manifest["canonical_url"]
            or candidate["result"].get("fidelity", {}).get("source_sha256") != candidate["sha256"]
            or (
                manifest["options"]["require_original"]
                and manifest["options"]["reference_sha256"] != candidate["sha256"]
            )
        ):
            raise stale()
        with closing(cache.connect()) as db:
            if state == "publishing":
                if manifest.get("chosen_id") != choice or (
                    manifest.get("intent")
                    and manifest["intent"].get("sha256") != candidate["sha256"]
                ):
                    raise stale()
                recovered = recover(db, directory, manifest, choice, cfg)
                if recovered:
                    return recovered
            path = directory / candidate["file_name"]
            if not workspace.safe(path, missing=True):
                raise stale()
            info = history.file_info(path)
            if (info["sha256"], info["bytes"]) != (candidate["sha256"], candidate["bytes"]):
                raise stale()
            args = Namespace(**manifest["options"])
            args.reference = None
            args.verified_candidate = True
            cfg = replace(
                cfg, name_pattern=args.name_pattern, providers_enabled=tuple(args.providers_enabled)
            )
            result = candidate["result"]
            meta = MediaMeta(
                result["video_id"],
                result["title"],
                result["author"],
                result["duration_s"],
                None,
                [Variant(candidate["variant"], "local")],
                None,
                candidate["provider"],
            )
            manifest.update(state="publishing", chosen_id=choice)
            workspace.write(directory / "manifest.json", manifest)

            def journal(target, digest):
                manifest["intent"] = {"name": target.name, "sha256": digest}
                workspace.write(directory / "manifest.json", manifest)

            result = download.publish_file(
                db,
                meta,
                path,
                ws.root,
                stem(meta, cfg.name_pattern),
                cfg,
                args,
                result,
                journal=journal,
                expected_sha256=candidate["sha256"],
            )
            return receipt(directory, manifest, choice, result, cfg)
