"""Fused-vs-original consistency and structural equivalence verdict."""
from __future__ import annotations

import numpy as np

from .bands import band_range_summary


def diff_stats(a: np.ndarray, b: np.ndarray, rtol: float = 1e-9,
               atol: float = 1e-12) -> dict:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.shape != b.shape:
        return {"shape_mismatch": True, "shape_a": list(a.shape),
                "shape_b": list(b.shape), "max_abs_diff": None,
                "max_rel_diff": None, "n_exceed": None, "n_elements": 0,
                "nonfinite_mismatch": True}
    finite_a = np.isfinite(a)
    finite_b = np.isfinite(b)
    nonfinite_mismatch = int(np.count_nonzero(finite_a != finite_b))
    mismatch_coords = np.argwhere(finite_a != finite_b)
    nonfinite_last_coords = sorted({int(row[-1]) for row in mismatch_coords})[
        :10] if mismatch_coords.size else []
    both = finite_a & finite_b
    if both.any():
        abs_diff = np.abs(a[both] - b[both])
        max_abs = float(np.max(abs_diff))
        denom = np.maximum(np.abs(b[both]), 1e-12)
        max_rel = float(np.max(abs_diff / denom))
        threshold = atol + rtol * np.abs(b[both])
        n_exceed = int(np.count_nonzero(abs_diff > threshold))
        # Coordinates of the largest divergence for band localization.
        flat_index = int(np.argmax(abs_diff))
        coord = np.unravel_index(flat_index, a.shape)[-1] if a.ndim else 0
    else:
        max_abs = None
        max_rel = None
        n_exceed = 0
        coord = 0
    return {"shape_mismatch": False, "max_abs_diff": max_abs,
            "max_rel_diff": max_rel, "nonfinite_mismatch": nonfinite_mismatch,
            "n_exceed_tolerance": n_exceed, "n_elements": int(a.size),
            "worst_last_coord": int(coord),
            "nonfinite_last_coords": nonfinite_last_coords,
            "n_nonfinite_a": int((~finite_a).sum()),
            "n_nonfinite_b": int((~finite_b).sum())}


def _within(stats: dict) -> bool:
    if stats.get("shape_mismatch") or stats.get("nonfinite_mismatch"):
        return False
    if stats["max_abs_diff"] is None:
        return stats["n_nonfinite_a"] == 0 and stats["n_nonfinite_b"] == 0
    return stats.get("n_exceed_tolerance", 0) == 0


def compare_equivalence(orig_graph: dict, orig_fwd, orig_ledger: dict,
                        cand_graph: dict, cand_fwd, cand_ledger: dict,
                        plan: dict, tol: dict | None = None) -> dict:
    tol = tol or {"rtol": 1e-9, "atol": 1e-12}
    rtol, atol = float(tol["rtol"]), float(tol["atol"])

    covered: set[str] = set()
    for product in plan["products"]:
        covered.update(product["covered_original_nodes"])

    unchanged_outputs = []
    unchanged_gradients = []
    failed_nodes: dict[str, str] = {}

    for node in orig_graph["nodes"]:
        nid = node["id"]
        if nid in covered:
            continue
        if nid not in cand_fwd.values:
            unchanged_outputs.append({"node_id": nid, "op": node["op"],
                                      "status": "missing_in_candidate"})
            failed_nodes[nid] = "missing_in_candidate"
            continue
        out_stats = diff_stats(orig_fwd.values[nid], cand_fwd.values[nid],
                               rtol, atol)
        out_ok = _within(out_stats)
        unchanged_outputs.append({"node_id": nid, "op": node["op"],
                                 "kind": "forward_value", "within_tol": out_ok,
                                 "stats": out_stats})
        if not out_ok:
            failed_nodes[nid] = "forward_output_divergence"

        if nid in orig_ledger["entries"] and nid in cand_ledger["entries"]:
            ga = np.asarray(
                orig_ledger["entries"][nid]["upstream_gradient"]["values"])
            gb = np.asarray(
                cand_ledger["entries"][nid]["upstream_gradient"]["values"])
            grad_stats = diff_stats(ga, gb, rtol * 100, atol * 100)
            grad_ok = _within(grad_stats)
            unchanged_gradients.append({"node_id": nid, "op": node["op"],
                                        "kind": "upstream_gradient",
                                        "within_tol": grad_ok,
                                        "stats": grad_stats})
            if not grad_ok and nid not in failed_nodes:
                failed_nodes[nid] = "gradient_divergence"

    product_checks = []
    affected_covered: list[str] = []
    divergent_coords: list[int] = []
    band_coords: list[int] = []

    for product in plan["products"]:
        fid = product["fused_node_id"]
        terminal = product["terminal_original_node"]
        check = {"fusion_id": product["fusion_id"], "fused_node_id": fid,
                 "covered_original_nodes": product["covered_original_nodes"]}
        if fid in cand_fwd.values and terminal in orig_fwd.values:
            out_stats = diff_stats(orig_fwd.values[terminal],
                                   cand_fwd.values[fid], rtol, atol)
            out_ok = _within(out_stats)
            check["terminal_output"] = {"within_tol": out_ok, "stats": out_stats}
            if not out_ok:
                affected_covered.extend(product["covered_original_nodes"])
                divergent_coords.append(out_stats.get("worst_last_coord", 0))
                band_coords.extend(out_stats.get("nonfinite_last_coords", []))
                band_coords.append(out_stats.get("worst_last_coord", 0))
        if fid in cand_ledger["entries"] and terminal in orig_ledger["entries"]:
            gt = np.asarray(
                orig_ledger["entries"][terminal]["upstream_gradient"]["values"])
            gf = np.asarray(
                cand_ledger["entries"][fid]["upstream_gradient"]["values"])
            grad_stats = diff_stats(gt, gf, rtol * 100, atol * 100)
            grad_ok = _within(grad_stats)
            check["fused_output_gradient"] = {"within_tol": grad_ok,
                                               "stats": grad_stats}
            if not grad_ok and not affected_covered:
                affected_covered.extend(product["covered_original_nodes"])
            band_coords.extend(grad_stats.get("nonfinite_last_coords", []))
            band_coords.append(grad_stats.get("worst_last_coord", 0))
        input_id = product.get("input_node")
        if input_id and input_id in orig_ledger["entries"] and \
                input_id in cand_ledger["entries"]:
            gi_o = np.asarray(
                orig_ledger["entries"][input_id]["upstream_gradient"]["values"])
            gi_c = np.asarray(
                cand_ledger["entries"][input_id]["upstream_gradient"]["values"])
            in_stats = diff_stats(gi_o, gi_c, rtol * 100, atol * 100)
            in_ok = _within(in_stats)
            check["chain_input_gradient"] = {"input_node": input_id,
                                              "within_tol": in_ok,
                                              "stats": in_stats}
            if not in_ok:
                failed_nodes[input_id] = "chain_input_gradient_divergence"
            band_coords.extend(in_stats.get("nonfinite_last_coords", []))
            band_coords.append(in_stats.get("worst_last_coord", 0))
        product_checks.append(check)

    failed_outputs = [c for c in unchanged_outputs if c.get("within_tol") is False]
    failed_grads = [c for c in unchanged_gradients if c.get("within_tol") is False]
    failed_products = [c for c in product_checks
                       if any(not v.get("within_tol", True)
                              for k, v in c.items()
                              if isinstance(v, dict) and "within_tol" in v)]

    equivalent = not (failed_outputs or failed_grads or failed_products)

    # Band localization: union of non-finite mismatch coordinates and the
    # worst finite-divergence coordinates across outputs and gradients.
    for c in failed_outputs + failed_grads:
        stats = c.get("stats", {})
        band_coords.extend(stats.get("nonfinite_last_coords", []))
        if stats.get("worst_last_coord") is not None:
            band_coords.append(stats["worst_last_coord"])
    band_coords = [c for c in band_coords if c is not None and c >= 0]
    band_loc = band_range_summary(orig_graph, sorted(set(band_coords)))

    affected_original_nodes = sorted(set(affected_covered) |
                                    set(failed_nodes.keys()))
    orphaned = [n["id"] for n in orig_graph["nodes"]
                if n["id"] not in cand_fwd.values]

    return {
        "schema": "equivalence-report/v1",
        "verdict": "equivalent" if equivalent else "semantic_change_detected",
        "equivalent": equivalent,
        "tolerance": tol,
        "fusion_policy": plan.get("fusion_policy"),
        "checked_unchanged_output_nodes": len(unchanged_outputs),
        "checked_unchanged_gradient_nodes": len(unchanged_gradients),
        "failed_unchanged_outputs": failed_outputs,
        "failed_unchanged_gradients": failed_grads,
        "product_checks": product_checks,
        "failed_products": [{"fusion_id": c["fusion_id"],
                             "fused_node_id": c["fused_node_id"]}
                            for c in failed_products],
        "affected_original_nodes": affected_original_nodes,
        "affected_bands": band_loc,
        "orphaned_nodes_in_candidate": orphaned,
        "conclusion": (
            "融合前后在所有未被覆盖节点的前向输出与梯度上一致，融合保持可微语义"
            if equivalent else
            "融合改变了可微语义：候选融合在链输出/边界梯度上超出容差，"
            "受影响原始节点与频段见 affected_original_nodes / affected_bands"),
    }
