"""处理台流水线与基于内容哈希的局部重算。

缓存粒度：
    样方级  —— 校正像素与逐样方参数，键由原始图像、白平衡、所属档位配置
               （分档边界）、档位求解相关声明参数共同决定；
    接缝级  —— 逐对色差与位移，键由两端样方键、重叠区标注与接缝阈值决定。
档位边界或白平衡改动时只重算受影响样方与其相邻接缝，底图/清单/报告随后整体重建，
重建逻辑对缓存像素与新像素一视同仁，因此受影响部分与全量重算逐像素一致。
"""

from __future__ import annotations

from pathlib import Path

from . import blend, calibration, correction, diagnostic, report, seams, validation
from .config import Config, ProjectPaths
from .utils import (canonical_hash, dump_json, file_hash, load_json, quad_id,
                    read_csv)


def _quad_key_payload(cfg: Config, paths: ProjectPaths, record: dict) -> dict:
    wb_rows = {row["quad_id"]: row for row in read_csv(paths.white_balance_csv)}
    edges = list(load_json(paths.bin_edges_json)["depth_edges"])
    depth = record["depth_m"]
    lower = [edge for edge in edges if edge <= depth]
    upper = [edge for edge in edges if edge > depth]
    relevant = ([max(lower)] if lower else []) + ([min(upper)] if upper else [])
    edges_hash = canonical_hash(relevant)
    return {
        "quad_id": record["quad_id"],
        "raw_hash": file_hash(paths.raw_png(record["quad_id"])),
        "white_balance": wb_rows[record["quad_id"]],
        # 仅纳入决定该样方归属的两条相邻边界，远处边界改动不使其失效
        "depth_edges_hash": edges_hash,
        "depth_bin": record["depth_bin"],
        "depth_m": record["depth_m"],
        "gain_limits": [cfg.gain_min, cfg.gain_max],
        "dark_quantile": cfg.dark_quantile,
        "neutral_target": cfg.neutral_target,
        "low_sat_ratio": cfg.low_sat_ratio,
        "output_bits": cfg.output_bits,
        "seed": cfg.seed,
    }


def _seam_key_payload(cfg: Config, paths: ProjectPaths, annotation: dict,
                      quad_keys: dict[str, str]) -> dict:
    left, right = annotation["pair"]
    return {
        "pair": annotation["pair"],
        "left_quad_key": quad_keys[left],
        "right_quad_key": quad_keys[right],
        "overlap_annotation": annotation,
        "strip_half_width": cfg.seam_strip_half_width,
        "thresholds": [cfg.color_watch, cfg.color_fail, cfg.shift_watch, cfg.shift_fail],
        "edge_shift_max_lag": cfg.edge_shift_max_lag,
    }


def _load_manifest(paths: ProjectPaths) -> dict:
    if paths.manifest_json.exists():
        return load_json(paths.manifest_json)
    return {"quad_keys": {}, "seam_keys": {}, "bin_edges_hash": None}


def run_pipeline(root: str | Path, cfg: Config | None = None, *,
                 full_rebuild: bool = False, bin_filter: int | None = None,
                 grade_filter: str | None = None) -> dict:
    cfg = cfg or Config()
    paths = ProjectPaths(Path(root))
    paths.ensure()
    manifest = {"quad_keys": {}, "seam_keys": {}, "bin_edges_hash": None}
    if not full_rebuild and paths.manifest_json.exists():
        manifest = load_json(paths.manifest_json)

    validated = validation.validate_inputs(cfg, paths)
    dump_json(paths.validation_json, validated)

    valid_records = [q for q in validated["quadrats"] if q["valid"]]
    current_quad_keys = {
        record["quad_id"]: canonical_hash(_quad_key_payload(cfg, paths, record))
        for record in valid_records
    }
    current_quad_payloads = {
        record["quad_id"]: _quad_key_payload(cfg, paths, record)
        for record in valid_records
    }

    recomputed_quads: list[str] = []
    recompute_reasons: dict[str, list[str]] = {}
    direct_change_quads: list[str] = []
    affected_bins: set[int] = set()
    for record in valid_records:
        qid = record["quad_id"]
        previous = manifest["quad_keys"].get(qid)
        current = current_quad_keys[qid]
        old_bin = manifest.get("quad_bins", {}).get(qid)
        if full_rebuild:
            reason = "full rebuild requested"
        elif previous is None:
            reason = "no cached quadrat key"
        elif previous != current:
            old_payload = manifest.get("quad_key_payloads", {}).get(qid, {})
            payload = current_quad_payloads[qid]
            changed_fields = [
                field for field in ("raw_hash", "white_balance", "depth_bin",
                                    "depth_edges_hash")
                if old_payload.get(field) != payload.get(field)]
            if not changed_fields:
                continue
            edge_changed = "depth_edges_hash" in changed_fields
            if edge_changed:
                reason = (f"depth bin changed {old_bin} -> {record['depth_bin']} "
                          "after bin-edge edit")
            else:
                reason = "raw image or white balance parameter changed"
        else:
            continue
        recomputed_quads.append(qid)
        recompute_reasons[qid] = [reason]
        direct_change_quads.append(qid)
        affected_bins.add(record["depth_bin"])
        if old_bin is not None and (
                old_bin != record["depth_bin"]
                or "depth_edges_hash" in current_quad_payloads[qid]
                and manifest.get("quad_key_payloads", {}).get(qid, {}).get(
                    "depth_edges_hash") != current_quad_payloads[qid]["depth_edges_hash"]):
            affected_bins.add(int(old_bin))

    # 分档 LS 是档位级池化估计：任一档成员变化，该档全部样方都需重算
    bin_members: dict[int, list[str]] = {}
    for record in valid_records:
        bin_members.setdefault(record["depth_bin"], []).append(record["quad_id"])
    for bin_no in sorted(affected_bins):
        for qid in bin_members.get(bin_no, []):
            if qid not in recompute_reasons:
                recomputed_quads.append(qid)
                recompute_reasons[qid] = [
                    f"bin {bin_no} pooled calibration changed by another member"]
    recomputed_quads.sort()

    # 清理失效样方缓存（含本次变为 invalid 的样方），保证不会残留明细外条目
    valid_ids = set(current_quad_keys)
    for cache in paths.cache_dir.glob("Q*_params.json"):
        qid = cache.stem.replace("_params", "")
        if qid not in valid_ids or qid in recomputed_quads:
            cache.unlink()
    for cache in paths.cache_dir.glob("Q*_corrected.npy"):
        qid = cache.stem.replace("_corrected", "")
        if qid not in valid_ids or qid in recomputed_quads:
            cache.unlink()

    if full_rebuild or recomputed_quads:
        calibration.calibrate(cfg, paths, validated)
    parameters = calibration.load_parameters(paths)

    # 校正：未命中缓存的样方才实际重算像素，命中项直接复用缓存 npy
    correction_check = correction.correct_all(
        cfg, paths, validated, parameters, set(recomputed_quads))

    # 接缝键与受影响接缝
    seam_annotations = validated["pair_annotations"]
    current_seam_keys: dict[str, str] = {}
    recomputed_seams: list[str] = []
    for annotation in seam_annotations:
        left, right = annotation["pair"]
        if left not in valid_ids or right not in valid_ids:
            continue
        payload = _seam_key_payload(cfg, paths, annotation, current_quad_keys)
        sid = f"{left}_{right}"
        current_seam_keys[sid] = canonical_hash(payload)
        previous = manifest["seam_keys"].get(sid)
        if full_rebuild or previous is None or previous != current_seam_keys[sid]:
            recomputed_seams.append(sid)
    for cache in paths.cache_dir.glob("seam_*.json"):
        sid = cache.stem.replace("seam_", "")
        if sid not in current_seam_keys or sid in recomputed_seams:
            cache.unlink()

    blend_result = blend.blend_mosaic(cfg, paths, validated)
    if recomputed_seams or full_rebuild or not paths.seam_json.exists():
        seam_rows = seams.analyze_seams(cfg, paths, validated, parameters)
    else:
        seam_rows = load_json(paths.seam_json)

    diagnostic.render_diagnostic(cfg, paths, validated, parameters, seam_rows,
                                 bin_filter=bin_filter, grade_filter=grade_filter)
    final_report = report.build_report(cfg, paths, validated, parameters,
                                       seam_rows, correction_check)

    new_manifest = {
        "quad_keys": current_quad_keys,
        "quad_key_payloads": current_quad_payloads,
        "seam_keys": current_seam_keys,
        "quad_bins": {record["quad_id"]: record["depth_bin"] for record in valid_records},
        "bin_edges_hash": canonical_hash(load_json(paths.bin_edges_json)),
        "config_hash": canonical_hash(cfg.to_dict()),
    }
    dump_json(paths.manifest_json, new_manifest)

    affected_neighbors = sorted({
        q for qid in recomputed_quads
        for q in (
            quad_id(int(qid[1:]) - 1) if int(qid[1:]) > 0 else None,
            quad_id(int(qid[1:]) + 1) if int(qid[1:]) < cfg.quad_count - 1 else None,
        ) if q and q in valid_ids
    })
    run_summary = {
        "mode": "full" if full_rebuild else "incremental",
        "recomputed_quadrats": recomputed_quads,
        "directly_changed_quadrats": direct_change_quads,
        "affected_bins": sorted(affected_bins),
        "recompute_reasons": recompute_reasons,
        "adjacent_quadrats": affected_neighbors,
        "recomputed_seams": recomputed_seams,
        "unchanged_quadrats": [q["quad_id"] for q in valid_records
                               if q["quad_id"] not in recomputed_quads],
        "validation_warnings": validated["warnings"],
        "blend_max_weight_sum_error":
            blend_result["check"]["max_weight_sum_deviation"],
        "over_threshold_seam_count":
            sum(1 for row in seam_rows if row["over_threshold"]),
        "rework_count": len(final_report["rework_list"]),
    }
    dump_json(paths.run_summary_json, run_summary)
    return run_summary
