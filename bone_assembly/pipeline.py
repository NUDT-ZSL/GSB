"""Pipeline orchestration: batch ingestion, representation extraction,
candidate matching, fracture validation, grouping, persistence and artifacts.

Two entry styles:

* :func:`run_batch` processes one batch directory against a :class:`LocalStore`
  (incremental reuse by content hash unless ``mode='full'``);
* :func:`compute_full_dataset` recomputes every fragment currently known to a
  store from its persisted file paths (used by consistency checks).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .config import config_fingerprint, load_config
from .errors import FragmentInputError
from .features import extract_representation, load_gray_image
from .fracture import best_pair_alignment
from .grouping import build_groups
from .matching import build_candidate_lists, compute_pair_score, parse_pair_key, rank_pair_rows
from .store import LocalStore
from .templates import load_templates
from .util import dump_json, load_json, sha256_bytes, sha256_file


def new_run_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{ts}-{uuid.uuid4().hex[:6]}"


def resolve_path(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (base / p).resolve()


def discover_batch(batch_dir: str | Path) -> dict:
    """Load a batch manifest, or auto-discover ``annotations/*.json``."""
    batch_dir = Path(batch_dir).resolve()
    manifest_path = batch_dir / "manifest.json"
    entries: list[dict] = []
    batch_id = batch_dir.name
    if manifest_path.exists():
        manifest = load_json(manifest_path)
        batch_id = manifest.get("batch_id", batch_dir.name)
        for item in manifest.get("fragments", []):
            fid = str(item["fragment_id"])
            ann_path = resolve_path(batch_dir, item["annotation"])
            img_rel = item.get("image")
            if img_rel:
                img_path = resolve_path(batch_dir, img_rel)
            else:
                img_path = _infer_image_path(batch_dir, fid, ann_path)
            entries.append({
                "fragment_id": fid,
                "annotation_path": ann_path,
                "image_path": img_path,
                "metadata_override": {k: v for k, v in item.items()
                                      if k not in ("fragment_id", "annotation", "image")},
            })
    else:
        ann_dir = batch_dir / "annotations"
        if not ann_dir.exists():
            ann_dir = batch_dir
        for ann_path in sorted(ann_dir.glob("*.json")):
            try:
                ann = load_json(ann_path)
            except Exception:
                ann = {}
            fid = str(ann.get("fragment_id", ann_path.stem))
            img_path = _infer_image_path(batch_dir, fid, ann_path)
            entries.append({
                "fragment_id": fid,
                "annotation_path": ann_path,
                "image_path": img_path,
                "metadata_override": {},
            })
    return {"batch_dir": batch_dir, "batch_id": batch_id, "entries": entries}


def _infer_image_path(batch_dir: Path, fid: str, ann_path: Path) -> Path:
    for candidate in (
        batch_dir / "images" / f"{fid}.png",
        batch_dir / "images" / f"{fid}.jpg",
        ann_path.parent.parent / "images" / f"{fid}.png",
        ann_path.with_suffix(".png"),
    ):
        if candidate.exists():
            return candidate.resolve()
    return (batch_dir / "images" / f"{fid}.png").resolve()


def load_entry_files(entry: dict) -> dict:
    """Read annotation + image for one entry; raise FragmentInputError."""
    ann_path = Path(entry["annotation_path"])
    if not ann_path.exists():
        raise FragmentInputError(
            "BONE_E1002_ANNOTATION_MISSING",
            f"标注文件不存在: {ann_path}",
            {"fragment_id": entry["fragment_id"], "path": str(ann_path)},
        )
    try:
        ann_bytes = ann_path.read_bytes()
        annotation = json_loads_bytes(ann_bytes)
    except FragmentInputError:
        raise
    except Exception as exc:
        raise FragmentInputError(
            "BONE_E1002_ANNOTATION_MISSING",
            f"标注文件无法解析: {ann_path} ({exc})",
            {"fragment_id": entry["fragment_id"], "path": str(ann_path), "error": str(exc)},
        ) from exc
    if not isinstance(annotation, dict):
        raise FragmentInputError(
            "BONE_E1002_ANNOTATION_MISSING",
            f"标注文件根节点不是对象: {ann_path}",
            {"fragment_id": entry["fragment_id"]},
        )
    image_gray = load_gray_image(entry["image_path"])
    image_sha = sha256_file(entry["image_path"])
    ann_sha = sha256_bytes(ann_bytes)
    return {
        "annotation": annotation,
        "image_gray": image_gray,
        "image_sha256": image_sha,
        "annotation_sha256": ann_sha,
        "content_hash": sha256_bytes(f"{image_sha}|{ann_sha}".encode("utf-8")),
    }


def json_loads_bytes(data: bytes):
    import json

    return json.loads(data.decode("utf-8"))


def compute_full_dataset(reps: dict[str, dict], annotations: dict[str, dict],
                         cfg: dict, templates: list) -> dict:
    """Run matching -> validation -> grouping over a complete rep set."""
    matching = build_candidate_lists(reps, cfg)
    verifications: dict[str, dict] = {}
    for key in matching["selected_pairs"]:
        a, b = parse_pair_key(key)
        outcome = best_pair_alignment(reps[a], reps[b], cfg.get("fracture", {}))
        verifications[key] = {
            "pair_key": key,
            "fragment_a": a,
            "fragment_b": b,
            **outcome,
        }
    grouping = build_groups(
        reps=reps, annotations=annotations, verifications=verifications,
        templates=templates, cfg=cfg,
    )
    return {
        "matching": matching,
        "verifications": verifications,
        "grouping": grouping,
    }


def full_recompute_from_store(store: LocalStore, cfg: dict, templates_dir: str | Path) -> dict:
    """Reload every OK fragment from persisted paths and recompute fully."""
    templates = load_templates(templates_dir, cfg)
    reps: dict[str, dict] = {}
    annotations: dict[str, dict] = {}
    for frag in store.all_fragments(status="ok"):
        fid = frag["fragment_id"]
        ann_path = frag["annotation_path"]
        image_path = frag["image_path"]
        annotation = load_json(ann_path)
        image_gray = load_gray_image(image_path)
        rep = extract_representation(
            fragment_id=fid,
            annotation=annotation,
            image_gray=image_gray,
            image_sha256=frag.get("image_sha256"),
            annotation_sha256=frag.get("annotation_sha256"),
            image_path=image_path,
            annotation_path=ann_path,
            cfg=cfg,
        )
        rep["content_hash"] = frag.get("content_hash")
        reps[fid] = rep
        annotations[fid] = annotation
    return compute_full_dataset(reps, annotations, cfg, templates)


def run_batch(*, batch_dir: str | Path, config_path: str | Path | None,
              store_dir: str | Path, output_dir: str | Path,
              templates_dir: str | Path = "data/templates",
              mode: str = "incremental",
              check_consistency: bool = False) -> dict:
    cfg = load_config(config_path)
    cfg_fp = config_fingerprint(cfg)
    store = LocalStore(store_dir)
    out_dir = Path(output_dir).resolve()
    run_id = new_run_id()
    run_artifact_dir = out_dir / "runs" / run_id
    run_artifact_dir.mkdir(parents=True, exist_ok=True)
    Path(store_dir).mkdir(parents=True, exist_ok=True)

    batch = discover_batch(batch_dir)
    parent_id = store.latest_run_id()
    store.create_run(run_id, mode, batch["batch_dir"], cfg_fp, parent_id)
    templates = load_templates(templates_dir, cfg)

    stats = {
        "batch_entries": len(batch["entries"]),
        "new": 0, "changed": 0, "reused_reps": 0,
        "recomputed_pairs": 0, "carried_pairs": 0,
        "revalidated_pairs": 0, "carried_verifications": 0,
        "valid_fragments": 0, "error_fragments": 0,
    }
    batch_errors: list[dict] = []
    dirty_ids: set[str] = set()
    batch_reps: dict[str, dict] = {}
    batch_annotations: dict[str, dict] = {}

    parent_run_row = None
    if parent_id:
        for r in store.list_runs(limit=20):
            if r["run_id"] == parent_id:
                parent_run_row = r
                break
    config_compatible = bool(
        mode != "full" and parent_run_row is not None
        and parent_run_row.get("config_fingerprint") == cfg_fp
    )
    prior_pair_rows: dict[str, dict] = {}
    prior_verifications: dict[str, dict] = {}
    if config_compatible:
        prior_pair_rows = {r["pair_key"]: r for r in store.load_pair_rows(parent_id)}
        prior_verifications = store.load_verifications(parent_id)

    # ---- ingest batch entries -------------------------------------------
    for entry in batch["entries"]:
        fid = entry["fragment_id"]
        stored = store.get_fragment(fid)
        try:
            files = load_entry_files(entry)
        except FragmentInputError as exc:
            err = exc.to_dict()
            err["fragment_id"] = fid
            batch_errors.append(err)
            stats["error_fragments"] += 1
            # Best-effort metadata from the annotation even when the image is
            # missing/unreadable, so error fragments remain retrievable by layer.
            meta_layer = entry["metadata_override"].get("layer")
            meta_spot: Any = {}
            meta_clean = None
            try:
                partial_ann = load_json(entry["annotation_path"])
                if isinstance(partial_ann, dict):
                    meta_layer = partial_ann.get("layer", meta_layer)
                    meta_spot = partial_ann.get("find_spot", {}) or {}
                    meta_clean = partial_ann.get("cleaning_state")
            except Exception:
                pass
            store.upsert_fragment(
                fragment_id=fid,
                layer=(stored["layer"] if stored and stored.get("layer") else meta_layer),
                find_spot=(stored and json_safe(stored.get("find_spot_json"))) or meta_spot,
                cleaning_state=(stored["cleaning_state"] if stored else meta_clean),
                image_path=str(entry["image_path"]),
                annotation_path=str(entry["annotation_path"]),
                image_sha256=None, annotation_sha256=None, content_hash=None,
                status="error", error=err, run_id=run_id,
            )
            continue

        annotation = files["annotation"]
        layer = annotation.get("layer", entry["metadata_override"].get("layer", "UNKNOWN"))
        find_spot = annotation.get("find_spot", entry["metadata_override"].get("find_spot", {}))
        cleaning_state = annotation.get("cleaning_state",
                                         entry["metadata_override"].get("cleaning_state", "unknown"))
        content_hash = files["content_hash"]
        is_new = stored is None
        hash_changed = stored is None or stored.get("content_hash") != content_hash
        force_full = mode == "full"
        needs_extract = force_full or is_new or hash_changed or not stored.get("rep_version")

        rep_version = store.upsert_fragment(
            fragment_id=fid, layer=layer, find_spot=find_spot,
            cleaning_state=cleaning_state, image_path=str(entry["image_path"]),
            annotation_path=str(entry["annotation_path"]),
            image_sha256=files["image_sha256"], annotation_sha256=files["annotation_sha256"],
            content_hash=content_hash, status="ok", error=None, run_id=run_id,
        )

        try:
            if needs_extract:
                rep = extract_representation(
                    fragment_id=fid, annotation=annotation, image_gray=files["image_gray"],
                    image_sha256=files["image_sha256"],
                    annotation_sha256=files["annotation_sha256"],
                    image_path=str(entry["image_path"]),
                    annotation_path=str(entry["annotation_path"]),
                    cfg=cfg,
                )
                rep["content_hash"] = content_hash
                store.save_representation(fid, rep_version, run_id, rep)
                batch_reps[fid] = rep
                dirty_ids.add(fid)
                if is_new:
                    stats["new"] += 1
                elif hash_changed:
                    stats["changed"] += 1
            else:
                rep = store.latest_representation(fid)
                if rep is None:  # pragma: no cover - defensive
                    rep = extract_representation(
                        fragment_id=fid, annotation=annotation, image_gray=files["image_gray"],
                        image_sha256=files["image_sha256"],
                        annotation_sha256=files["annotation_sha256"],
                        image_path=str(entry["image_path"]),
                        annotation_path=str(entry["annotation_path"]), cfg=cfg,
                    )
                    store.save_representation(fid, rep_version, run_id, rep)
                    dirty_ids.add(fid)
                    stats["changed"] += 1
                else:
                    stats["reused_reps"] += 1
                batch_reps[fid] = rep
            batch_annotations[fid] = annotation
        except FragmentInputError as exc:
            err = exc.to_dict()
            err["fragment_id"] = fid
            batch_errors.append(err)
            stats["error_fragments"] += 1
            store.upsert_fragment(
                fragment_id=fid, layer=layer, find_spot=find_spot,
                cleaning_state=cleaning_state, image_path=str(entry["image_path"]),
                annotation_path=str(entry["annotation_path"]),
                image_sha256=files["image_sha256"], annotation_sha256=files["annotation_sha256"],
                content_hash=content_hash, status="error", error=err, run_id=run_id,
            )
            continue

    # ---- assemble active dataset (union of all known OK fragments) -------
    active_rows = store.all_fragments(status="ok")
    ids = sorted(r["fragment_id"] for r in active_rows)
    reps: dict[str, dict] = {}
    annotations: dict[str, dict] = {}
    for fid in ids:
        if fid in batch_reps:
            reps[fid] = batch_reps[fid]
            annotations[fid] = batch_annotations[fid]
        else:
            rep = store.latest_representation(fid)
            if rep is None:  # pragma: no cover
                continue
            reps[fid] = rep
            annotations[fid] = load_json(store.get_fragment(fid)["annotation_path"])
    ids = sorted(reps.keys())
    stats["valid_fragments"] = len(ids)

    # ---- pairwise scores: recompute affected, carry the rest -------------
    all_rows: list[dict] = []
    carried_pair_keys: set[str] = set()
    affected_pair_keys: set[str] = set()
    if mode == "full" or not config_compatible or not prior_pair_rows:
        matching = build_candidate_lists(reps, cfg)
        all_rows = matching["pair_rows"]
        stats["recomputed_pairs"] = len(all_rows)
        selected_pairs = matching["selected_pairs"]
        pair_index = matching["pair_index"]
    else:
        from itertools import combinations

        for a, b in combinations(ids, 2):
            key = f"{a}|{b}" if a < b else f"{b}|{a}"
            affected = any(x in dirty_ids for x in (a, b)) or key not in prior_pair_rows
            if affected:
                row = compute_pair_score(reps[a], reps[b], cfg)
                all_rows.append(row)
                affected_pair_keys.add(key)
                stats["recomputed_pairs"] += 1
            else:
                row = dict(prior_pair_rows[key])
                row["_carried"] = True
                all_rows.append(row)
                carried_pair_keys.add(key)
                stats["carried_pairs"] += 1
        ranked = rank_pair_rows(all_rows, ids, cfg)
        all_rows = ranked["pair_rows"]
        selected_pairs = ranked["selected_pairs"]
        pair_index = ranked["pair_index"]
        matching = ranked

    # ---- geometry validation for selected pairs --------------------------
    verifications: dict[str, dict] = dict(prior_verifications)
    carried_verif_keys: set[str] = set()
    for key in selected_pairs:
        a, b = parse_pair_key(key)
        score_was_recomputed = key in affected_pair_keys or mode == "full" \
            or not config_compatible or not prior_pair_rows
        if key in prior_verifications and not score_was_recomputed:
            verifications[key] = prior_verifications[key]
            carried_verif_keys.add(key)
            stats["carried_verifications"] += 1
            continue
        outcome = best_pair_alignment(reps[a], reps[b], cfg.get("fracture", {}))
        verifications[key] = {
            "pair_key": key, "fragment_a": a, "fragment_b": b, **outcome,
        }
        stats["revalidated_pairs"] += 1

    grouping = build_groups(
        reps=reps, annotations=annotations, verifications=verifications,
        templates=templates, cfg=cfg,
    )
    stats["groups"] = len(grouping["groups"])
    stats["review"] = len(grouping["reviews"])

    computation = {
        "matching": matching if mode == "full" or not config_compatible or not prior_pair_rows
        else {"pair_rows": all_rows, "pair_index": pair_index,
              "candidates": _candidate_views_from_rows(all_rows, ids),
              "selected_pairs": selected_pairs},
        "verifications": verifications,
        "grouping": grouping,
    }

    # ---- artifacts --------------------------------------------------------
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    candidates_payload = {
        "run_id": run_id, "mode": mode, "batch_id": batch["batch_id"],
        "generated_at": generated_at, "config_fingerprint": cfg_fp,
        "candidates": computation["matching"]["candidates"],
    }
    verifications_payload = {
        "run_id": run_id, "generated_at": generated_at,
        "verifications": [verifications[k] for k in sorted(verifications)],
    }
    groups_payload = {
        "run_id": run_id, "generated_at": generated_at,
        "groups": grouping["groups"],
    }
    review_payload = {
        "run_id": run_id, "generated_at": generated_at,
        "review_list": grouping["reviews"],
    }
    errors_payload = {
        "run_id": run_id, "generated_at": generated_at,
        "batch_errors": batch_errors,
        "registry_error_fragments": [
            {"fragment_id": r["fragment_id"], "error_code": r["error_code"],
             "error_message": r["error_message"], "layer": r["layer"]}
            for r in store.all_fragments(status="error")
        ],
    }
    report = {
        "run_id": run_id, "mode": mode, "batch_id": batch["batch_id"],
        "batch_dir": str(batch["batch_dir"]), "parent_run_id": parent_id,
        "generated_at": generated_at, "config_fingerprint": cfg_fp,
        "stats": stats,
        "n_candidate_fragments": len(ids),
        "n_pair_scores": len(all_rows),
        "n_selected_for_validation": len(selected_pairs),
        "n_passed_pairs": grouping["passed_edge_count"],
        "n_failed_validated_pairs": grouping["failed_pair_count"],
        "n_groups": len(grouping["groups"]),
        "n_review": len(grouping["reviews"]),
        "n_batch_errors": len(batch_errors),
        "group_summary": [
            {"group_id": g["group_id"], "status": g["status"],
             "part": g.get("part_name_zh") or g.get("part_name"),
             "part_template_id": g.get("part_template_id"),
             "members": g["members"], "pair_count": g["pair_count"],
             "part_confidence": g["part_confidence"]}
            for g in grouping["groups"]
        ],
        "review_summary": [
            {"fragment_id": r["fragment_id"], "reasons": r["reasons"], "layer": r.get("layer")}
            for r in grouping["reviews"]
        ],
        "error_summary": [
            {"fragment_id": e["fragment_id"], "code": e["code"], "message": e["message"]}
            for e in batch_errors
        ],
    }
    representations_payload = {
        "run_id": run_id, "generated_at": generated_at,
        "n_representations": len(reps),
        "representations": reps,
    }

    for name, payload in (
        ("representations", representations_payload),
        ("candidates", candidates_payload),
        ("verifications", verifications_payload),
        ("groups", groups_payload),
        ("review", review_payload),
        ("errors", errors_payload),
        ("report", report),
    ):
        dump_json(run_artifact_dir / f"{name}.json", payload)
        dump_json(out_dir / f"{name}.json", payload)

    # ---- persistence ------------------------------------------------------
    store.save_pair_rows(run_id, all_rows, carried_keys=carried_pair_keys)
    store.save_verifications(run_id, verifications, carried_keys=carried_verif_keys)
    store.save_groups(run_id, grouping["groups"])
    store.save_reviews(run_id, grouping["reviews"])
    store.finish_run(run_id, stats, report)

    consistency_report = None
    if check_consistency:
        from .incremental import check_incremental_consistency

        consistency_report = check_incremental_consistency(
            store=store, cfg=cfg, templates_dir=templates_dir,
            current_computation=computation, run_id=run_id,
            output_dir=run_artifact_dir,
        )
        dump_json(run_artifact_dir / "consistency.json", consistency_report)
        dump_json(out_dir / "consistency.json", consistency_report)

    return {
        "run_id": run_id, "store": store, "cfg": cfg, "stats": stats,
        "computation": computation, "report": report,
        "consistency": consistency_report,
        "artifact_dir": str(run_artifact_dir),
    }


def _candidate_views_from_rows(all_rows: list[dict], ids: list[str]) -> dict:
    """Rebuild per-fragment candidate views from ranked rows."""
    candidates: dict[str, list[dict]] = {fid: [] for fid in ids}
    for row in all_rows:
        candidates[row["fragment_a"]].append(row)
        candidates[row["fragment_b"]].append(row)
    for fid in ids:
        candidates[fid].sort(key=lambda r: (-r["fused_similarity"], r["pair_key"]))
    output: dict[str, list[dict]] = {}
    for fid in ids:
        view = []
        for rank, row in enumerate(candidates[fid], start=1):
            other = row["fragment_b"] if row["fragment_a"] == fid else row["fragment_a"]
            view.append({
                "rank": rank,
                "fragment_id": other,
                "pair_key": row["pair_key"],
                "fused_similarity": row["fused_similarity"],
                "shape_similarity": row["shape_similarity"],
                "texture_similarity": row["texture_similarity"],
                "shape_contribution": row["shape_contribution"],
                "texture_contribution": row["texture_contribution"],
                "shape_distance": row["shape_distance"],
                "shape_sc_dist": row["shape_sc_dist"],
                "shape_curv_dist": row["shape_curv_dist"],
                "shape_edge_curv_dist": row["shape_edge_curv_dist"],
                "texture_distance": row["texture_distance"],
                "texture_used": row["texture_used"],
                "selected_for_validation": row.get("selected_for_validation", False),
            })
        output[fid] = view
    return output


def json_safe(value: Any) -> dict:
    if isinstance(value, str):
        try:
            import json
            return json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}
