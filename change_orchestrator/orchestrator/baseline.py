"""人工标注冲突样本的验收核对（任务验收条款）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import ConflictPair
from .pipeline import AdjudicationResult, adjudicate_dir


def load_annotation(baseline_dir: str | Path) -> dict[str, Any]:
    path = Path(baseline_dir) / "annotations.json"
    return json.loads(path.read_text(encoding="utf-8"))


def verify_annotation(result: AdjudicationResult, annotation: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def record(check_id: str, name: str, ok: bool, detail: Any) -> None:
        checks.append({"check_id": check_id, "name": name, "ok": bool(ok),
                       "detail": detail})

    pair_map = result.analysis.pair_map
    computed_keys = set(pair_map)
    annotated = annotation.get("conflict_pairs", [])
    annotated_keys = {ConflictPair.key(p["a"], p["b"]) for p in annotated}

    missing_edges = sorted(annotated_keys - computed_keys)
    extra_edges = sorted(computed_keys - annotated_keys)
    record("conflict_edge_set", "冲突对集合与人工标注完全一致",
           not missing_edges and not extra_edges,
           {"annotated_count": len(annotated_keys),
            "computed_count": len(computed_keys),
            "missing_edges": missing_edges, "extra_edges": extra_edges})

    type_results: list[dict[str, Any]] = []
    type_all_ok = True
    for item in annotated:
        key = ConflictPair.key(item["a"], item["b"])
        pair = pair_map.get(key)
        if pair is None:
            type_results.append({"pair": key, "ok": False, "reason": "edge_missing"})
            type_all_ok = False
            continue
        expected_types = set(item["types"])
        actual_types = set(pair.conflict_types)
        expected_primary = item.get("primary_type")
        primary_ok = expected_primary is None or pair.primary_type == expected_primary
        ok = expected_types == actual_types and primary_ok
        type_all_ok = type_all_ok and ok
        type_results.append({
            "pair": key, "ok": ok,
            "expected_types": sorted(expected_types),
            "actual_types": pair.conflict_types,
            "expected_primary": expected_primary,
            "actual_primary": pair.primary_type,
            "basis": pair.basis,
        })
    record("conflict_type_attribution", "每条标注边的三类冲突归因与主类型一致",
           type_all_ok, {"per_pair": type_results})

    expected_min = int(annotation["min_batches"])
    proven_min = result.solve.min_conflict_batches
    planned = len(result.batches)
    min_ok = proven_min == expected_min and planned == expected_min
    record("min_batch_count", f"最小批次数={expected_min}（精确下界证明且实际编排一致）",
           min_ok, {"annotated_min_batches": expected_min,
                    "clique_lower_bound_proven": proven_min,
                    "ordered_min_batches": result.solve.ordered_min_batches,
                    "solve_optimal_proven": result.solve.optimal_proven,
                    "planned_batch_count": planned})

    expected_batches = annotation.get("reference_batches")
    if expected_batches is not None:
        actual_batches = [b.ordered_change_ids for b in result.batches]
        ref_ok = actual_batches == expected_batches
        record("reference_batch_order", "参考批次划分与批内先后逐批一致",
               ref_ok, {"expected": expected_batches, "actual": actual_batches})
    else:
        record("reference_batch_order", "未提供参考批次，跳过", True, {})

    order_results: list[dict[str, Any]] = []
    order_all_ok = True
    positions = result.verification.global_positions
    for exp in annotation.get("order_expectations", []):
        before, after = exp["before"], exp["after"]
        ok = before in positions and after in positions and positions[before] < positions[after]
        order_all_ok = order_all_ok and ok
        order_results.append({"before": before, "after": after, "ok": ok,
                              "global_position_before": positions.get(before),
                              "global_position_after": positions.get(after),
                              "reason": exp.get("reason", "")})
    record("order_expectations", "标注的前驱先行关系全部满足",
           order_all_ok, {"expectations": order_results})

    intra = annotation.get("intra_batch_expectations", {})
    intra_results: list[dict[str, Any]] = []
    intra_all_ok = True
    for batch_key, expected_order in intra.items():
        try:
            batch_no = int(batch_key.replace("batch_", ""))
        except ValueError:
            batch_no = None
        actual_order = None
        if batch_no is not None and 1 <= batch_no <= len(result.batches):
            actual_order = result.batches[batch_no - 1].ordered_change_ids
        ok = actual_order == expected_order
        intra_all_ok = intra_all_ok and ok
        intra_results.append({"batch": batch_key, "ok": ok,
                              "expected": expected_order, "actual": actual_order})
    if intra:
        record("intra_batch_order", "逐批批内顺序与人工标注一致",
               intra_all_ok, {"batches": intra_results})

    record("kernel_self_check", "内核自身次序/独立性/容量校验通过",
           result.verification.ok,
           {"violations": result.verification.violations})

    overall = all(c["ok"] for c in checks)
    return {
        "sample_id": annotation.get("sample_id"),
        "ok": overall,
        "checks": checks,
        "failed_checks": [c["check_id"] for c in checks if not c["ok"]],
        "result_fingerprint": result.result_fingerprint,
    }


def verify_baseline_dir(baseline_dir: str | Path) -> dict[str, Any]:
    annotation = load_annotation(baseline_dir)
    result = adjudicate_dir(baseline_dir)
    return verify_annotation(result, annotation)
