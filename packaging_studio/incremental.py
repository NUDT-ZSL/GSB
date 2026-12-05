from __future__ import annotations

import copy
import json
from typing import Any

import numpy as np

from .diagnostics import build_diagnostics
from .mapping import map_panel_with_protection
from .seams import compute_panel_seam_record


def apply_event(spec: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    updated = copy.deepcopy(spec)
    event_type = str(event.get("type"))
    if event_type == "target_size":
        panel_id = str(event["panel_id"])
        panel = next(p for p in updated["panels"] if str(p["id"]) == panel_id)
        panel["target_width"] = int(event["target_width"])
        panel["target_height"] = int(event["target_height"])
    elif event_type == "fold_angle":
        fold_id = str(event["fold_id"])
        fold = next(f for f in updated["fold_lines"] if str(f["id"]) == fold_id)
        fold["angle_deg"] = float(event["angle_deg"])
    elif event_type == "deformation_warp":
        updated.setdefault("deformation_warp", {})[str(event.get("panel_id", "global"))] = {
            key: value for key, value in event.items() if key not in {"id", "type", "case_id"}
        }
    else:
        raise ValueError(f"Unsupported deformation event type: {event_type}")
    updated["active_event_id"] = str(event["id"])
    return updated


def affected_scope(spec: dict[str, Any], event: dict[str, Any]) -> dict[str, list[str]]:
    event_type = str(event.get("type"))
    affected_panels: set[str] = set()
    affected_folds: set[str] = set()
    if event_type == "target_size":
        pid = str(event["panel_id"])
        affected_panels.add(pid)
        for fold in spec.get("fold_lines", []):
            if pid in [str(item) for item in fold.get("panel_ids", [])]:
                affected_folds.add(str(fold["id"]))
        panel = next((p for p in spec["panels"] if str(p["id"]) == pid), None)
        if panel and panel.get("reference_fold_id"):
            affected_folds.add(str(panel["reference_fold_id"]))
    elif event_type == "fold_angle":
        fid = str(event["fold_id"])
        affected_folds.add(fid)
        fold = next(f for f in spec["fold_lines"] if str(f["id"]) == fid)
        affected_panels.update(str(pid) for pid in fold.get("panel_ids", []))
    else:
        affected_panels.update(str(p["id"]) for p in spec["panels"])
        affected_folds.update(str(f["id"]) for f in spec.get("fold_lines", []))
    return {"panels": sorted(affected_panels), "folds": sorted(affected_folds)}


def run_incremental_update(base_result: Any, updated_spec: dict[str, Any],
                           event: dict[str, Any], config: Any) -> dict[str, Any]:
    scope = affected_scope(updated_spec, event)
    geometry = base_result.geometry
    saliency = base_result.saliency
    seams_data = copy.deepcopy(base_result.seams)
    panel_maps = dict(base_result.panel_maps)

    recomputed_steps: list[dict[str, str]] = []
    blocked = geometry.protection_mask
    for pid in scope["panels"]:
        panel = next(p for p in updated_spec["panels"] if str(p["id"]) == pid)
        seams_data["seams_by_panel"][pid] = compute_panel_seam_record(
            updated_spec, geometry, saliency, panel, config, blocked
        )
        recomputed_steps.append({"step": "dp_seam_search", "panel_id": pid})

        panel_maps[pid] = map_panel_with_protection(
            updated_spec, geometry, updated_spec["_pattern"], panel, config
        )
        recomputed_steps.append({"step": "fold_mapping_resample", "panel_id": pid})

    diagnostics = build_diagnostics(
        updated_spec, geometry, saliency, seams_data, panel_maps, config
    )
    recomputed_steps.append({"step": "downstream_diagnostics_refresh", "scope": ",".join(scope["folds"])})
    return {
        "spec": updated_spec,
        "geometry": geometry,
        "saliency": saliency,
        "seams": seams_data,
        "panel_maps": panel_maps,
        "diagnostics": diagnostics,
        "scope": scope,
        "recomputed_steps": recomputed_steps,
        "reused_steps": [
            {"step": "sample_generation", "status": "cached"},
            {"step": "geometry_parsing", "status": "cached"},
            {"step": "saliency_map", "status": "cached"},
            *[{"step": "dp_seam_search", "panel_id": pid, "status": "reused"}
              for pid in base_result.panel_maps.keys() if pid not in scope["panels"]],
            *[{"step": "fold_mapping_resample", "panel_id": pid, "status": "reused"}
              for pid in base_result.panel_maps.keys() if pid not in scope["panels"]],
        ],
    }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=_json_default, separators=(",", ":"))


def _json_default(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return str(value)


def _compare_panel_maps(full_result: Any, incremental: dict[str, Any]) -> dict[str, Any]:
    comparisons = {}
    total_pixel_diff = 0
    all_exact = True
    for pid, full_map in full_result.panel_maps.items():
        inc_map = incremental["panel_maps"][pid]
        full_image = np.asarray(full_map["pattern"])
        inc_image = np.asarray(inc_map["pattern"])
        shape_match = full_image.shape == inc_image.shape
        if shape_match:
            difference = np.abs(full_image.astype(np.int64) - inc_image.astype(np.int64))
            pixel_diff_count = int(np.count_nonzero(difference))
            max_abs_diff = float(difference.max()) if difference.size else 0.0
        else:
            pixel_diff_count = -1
            max_abs_diff = float("inf")
        image_exact = bool(shape_match and pixel_diff_count == 0 and max_abs_diff <= 0.0)
        center_exact = _canonical_json(full_map["protection_centers"]) == _canonical_json(
            inc_map["protection_centers"]
        )
        comparisons[pid] = {
            "shape_full": list(full_image.shape),
            "shape_incremental": list(inc_image.shape),
            "shape_match": bool(shape_match),
            "pixel_diff_count": pixel_diff_count,
            "max_abs_diff": max_abs_diff,
            "image_exact": image_exact,
            "protection_center_records_exact": bool(center_exact),
            "affected": pid in incremental["scope"]["panels"],
        }
        total_pixel_diff += max(0, pixel_diff_count)
        all_exact &= image_exact and center_exact
    return {"panels": comparisons, "total_pixel_diff_count": total_pixel_diff,
            "all_panel_outputs_exact": bool(all_exact)}


def _compare_seams(full_result: Any, incremental: dict[str, Any]) -> dict[str, Any]:
    comparisons = {}
    all_exact = True
    for pid, full_record in full_result.seams["seams_by_panel"].items():
        inc_record = incremental["seams"]["seams_by_panel"][pid]
        orientation_results = {}
        panel_exact = True
        for orientation in ("vertical", "horizontal"):
            full_seam = full_record[orientation]
            inc_seam = inc_record[orientation]
            path_exact = full_seam.get("path") == inc_seam.get("path")
            cost_exact = _canonical_json(full_seam.get("cost_trace")) == _canonical_json(
                inc_seam.get("cost_trace")
            )
            total_exact = full_seam.get("total_cost") == inc_seam.get("total_cost")
            exact = bool(path_exact and cost_exact and total_exact)
            orientation_results[orientation] = {
                "path_exact": bool(path_exact),
                "cost_trace_exact": bool(cost_exact),
                "total_cost_exact": bool(total_exact),
                "exact": exact,
            }
            panel_exact &= exact
        primary_exact = full_record["primary_orientation"] == inc_record["primary_orientation"]
        comparisons[pid] = {"orientations": orientation_results,
                            "primary_orientation_exact": bool(primary_exact),
                            "exact": bool(panel_exact and primary_exact),
                            "affected": pid in incremental["scope"]["panels"]}
        all_exact &= comparisons[pid]["exact"]
    return {"panels": comparisons, "all_seams_exact": bool(all_exact)}


def attribute_mismatch(scope: dict[str, list[str]], panel_comparison: dict[str, Any],
                      seam_comparison: dict[str, Any], diagnostic_exact: bool) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    for pid, comparison in panel_comparison["panels"].items():
        seam_exact = seam_comparison["panels"][pid]["exact"]
        if not seam_exact:
            mismatches.append({
                "scope": f"panel:{pid}", "step": "dp_seam_search",
                "attribution": "接缝路径或累计代价不一致，偏差来自纵向/横向 DP 搜索输入或状态回溯。",
                "evidence": seam_comparison["panels"][pid],
            })
        if not comparison["image_exact"]:
            step = "fold_mapping_resample" if seam_exact else "upstream_seam_then_mapping"
            mismatches.append({
                "scope": f"panel:{pid}", "step": step,
                "attribution": "折面重采样像素不一致；若接缝一致则定位到折叠帧/双线性重采样步骤。",
                "pixel_diff_count": comparison["pixel_diff_count"],
                "max_abs_diff": comparison["max_abs_diff"],
                "tolerance_px": 0,
                "outside_tolerance": bool(comparison["max_abs_diff"] > 0),
            })
        if not comparison["protection_center_records_exact"]:
            mismatches.append({
                "scope": f"panel:{pid}", "step": "analytic_center_mapping",
                "attribution": "保护区中心解析映射记录不一致，定位到 FoldFrame/坐标补偿步骤。",
            })
    if not diagnostic_exact:
        mismatches.append({
            "scope": f"folds:{','.join(scope['folds'])}",
            "step": "phase_and_diagnostic_refresh",
            "attribution": "诊断 JSON 不一致，定位到跨缝相位/关键保留度/问题汇总步骤。",
        })
    return mismatches


def compare_incremental_and_full(full_result: Any, incremental: dict[str, Any],
                                 event: dict[str, Any]) -> dict[str, Any]:
    panel_comparison = _compare_panel_maps(full_result, incremental)
    seam_comparison = _compare_seams(full_result, incremental)
    diagnostics_full = _canonical_json(full_result.diagnostics)
    diagnostics_inc = _canonical_json(incremental["diagnostics"])
    diagnostic_exact = diagnostics_full == diagnostics_inc
    saliency_exact = bool(np.array_equal(
        full_result.saliency.saliency, incremental["saliency"].saliency
    ))
    scope = incremental["scope"]
    mismatches = attribute_mismatch(scope, panel_comparison, seam_comparison, diagnostic_exact)
    overall_exact = bool(
        panel_comparison["all_panel_outputs_exact"]
        and seam_comparison["all_seams_exact"]
        and diagnostic_exact
        and saliency_exact
        and not mismatches
    )
    return {
        "event_id": event.get("id"),
        "event_type": event.get("type"),
        "scope": scope,
        "recomputed_steps": incremental["recomputed_steps"],
        "saliency_exact_reused": saliency_exact,
        "seam_comparison": seam_comparison,
        "panel_comparison": panel_comparison,
        "diagnostics_exact": diagnostic_exact,
        "mismatches": mismatches,
        "overall_pixel_and_structure_exact": overall_exact,
        "acceptance": "PASS" if overall_exact else "FAIL",
    }


def verify_event_consistency(base_result: Any, run_spec: dict[str, Any],
                             event: dict[str, Any], config: Any) -> dict[str, Any]:
    from .pipeline import run_pipeline

    updated_spec = apply_event(run_spec, event)
    full_result = run_pipeline(updated_spec, config)
    incremental = run_incremental_update(base_result, updated_spec, event, config)
    comparison = compare_incremental_and_full(full_result, incremental, event)
    return {
        "event": event,
        "updated_spec_snapshot": {
            "active_event_id": updated_spec.get("active_event_id"),
            "panels": [{"id": p["id"], "target_width": p["target_width"],
                        "target_height": p["target_height"]} for p in updated_spec["panels"]],
            "fold_lines": [{"id": f["id"], "angle_deg": f.get("angle_deg")}
                           for f in updated_spec["fold_lines"]],
        },
        "comparison": comparison,
    }
