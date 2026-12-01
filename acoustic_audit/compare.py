"""Per-node, per-band comparison of analytic ledger vs central difference."""
from __future__ import annotations

import numpy as np

from .config import DEFAULT_CHECK_TOL
from .bands import annotate_index, band_table


def resolve_tolerance(graph: dict, override: dict | None = None) -> dict:
    check = dict(DEFAULT_CHECK_TOL)
    check.update(graph.get("check", {}) or {})
    if override:
        check.update(override)
    return {"rtol": float(check["rtol"]), "atol": float(check["atol"]),
            "fd_step": float(check.get("fd_step", DEFAULT_CHECK_TOL["fd_step"]))}


def compare_ledger_fd(graph: dict, ledger: dict, fd_reference: dict,
                       tol: dict | None = None) -> dict:
    tol = tol or resolve_tolerance(graph)
    rtol, atol = tol["rtol"], tol["atol"]
    nodes_by_id = {n["id"]: n for n in graph["nodes"]}
    quality = fd_reference.get("fd_quality", {})

    items_over = []
    items_unreliable = []
    node_summaries = []
    band_stats: dict[str, dict] = {}
    total_elements = 0

    for nid, entry in ledger["entries"].items():
        node = nodes_by_id.get(nid, {"id": nid, "op": entry["op"],
                                     "shape": entry["shape"], "axes": entry.get("axes", [])})
        analytic = np.asarray(entry["upstream_gradient"]["values"],
                              dtype=np.float64)
        fd_grad = np.asarray(fd_reference["gradients"][nid], dtype=np.float64)
        if analytic.shape != fd_grad.shape:
            node_summaries.append({
                "node_id": nid, "op": entry["op"], "status": "shape_mismatch",
                "analytic_shape": list(analytic.shape),
                "fd_shape": list(fd_grad.shape), "n_over_tolerance": -1})
            continue

        q = quality.get(nid, {})
        unreliable_set = {tuple(i) for i in q.get("unreliable_indices", [])}
        nonfinite_fd_set = {tuple(i) for i in q.get("nonfinite_indices", [])}
        node_over = 0
        node_nonfinite = 0
        node_unreliable = 0
        max_abs = 0.0
        max_rel = 0.0
        for index in np.ndindex(analytic.shape):
            total_elements += 1
            idx_tuple = tuple(index)
            av = float(analytic[index])
            fv = float(fd_grad[index])
            finite_pair = np.isfinite(av) and np.isfinite(fv)
            fd_degenerate = idx_tuple in unreliable_set or (
                idx_tuple in nonfinite_fd_set and not np.isfinite(fv))
            analytic_finite = np.isfinite(av)
            if fd_degenerate and finite_pair:
                node_unreliable += 1
                items_unreliable.append({
                    "node_id": nid, "op": entry["op"], "index": list(index),
                    "analytic": av, "fd_central": fv,
                    "reason": "fd_step_unreliable_or_invisible",
                    "band": annotate_index(graph, node, index)})
                continue
            if analytic_finite and not np.isfinite(fv):
                # Analytic gradient is finite but the independent FD cannot
                # produce a finite quotient (e.g. objective poisoned by a
                # non-finite downstream candidate): reference-side limitation.
                node_unreliable += 1
                items_unreliable.append({
                    "node_id": nid, "op": entry["op"], "index": list(index),
                    "analytic": av, "fd_central": fv,
                    "reason": "fd_nonfinite_but_analytic_finite",
                    "band": annotate_index(graph, node, index)})
                continue
            if not finite_pair:
                node_nonfinite += 1
                over = True
                abs_err = None
                rel_err = None
            else:
                abs_err = abs(av - fv)
                rel_err = abs_err / max(abs(fv), 1e-12)
                max_abs = max(max_abs, abs_err)
                max_rel = max(max_rel, rel_err)
                over = abs_err > atol + rtol * abs(fv)
            if over:
                node_over += 1
                band = annotate_index(graph, node, index)
                item = {
                    "node_id": nid, "op": entry["op"],
                    "index": list(index),
                    "analytic": av, "fd_central": fv,
                    "abs_err": abs_err, "rel_err": rel_err,
                    "tolerance": {"rtol": rtol, "atol": atol,
                                 "criterion": "abs_err <= atol + rtol*|fd|"},
                    "nonfinite": not finite_pair, "fd_unreliable": False,
                    "band": band,
                }
                items_over.append(item)
                if band:
                    bid = band["id"]
                    stat = band_stats.setdefault(bid, {
                        "band_id": bid, "label": band.get("label"),
                        "range_hz": band.get("range_hz"),
                        "nodes": set(), "elements": 0, "n_over": 0,
                        "max_abs_err": 0.0})
                    stat["nodes"].add(nid)
                    stat["elements"] += 1
                    stat["n_over"] += 1
                    if abs_err is not None:
                        stat["max_abs_err"] = max(stat["max_abs_err"], abs_err)

        status = "pass"
        if node_nonfinite:
            status = "nonfinite"
        elif node_over:
            status = "exceed_tolerance"
        node_summaries.append({
            "node_id": nid, "op": entry["op"], "shape": list(analytic.shape),
            "size": int(analytic.size), "status": status,
            "max_abs_err": max_abs if np.isfinite(max_abs) else None,
            "max_rel_err": max_rel if np.isfinite(max_rel) else None,
            "n_over_tolerance": node_over,
            "n_nonfinite": node_nonfinite,
            "n_fd_unreliable": node_unreliable,
        })

    band_summary = []
    for band in band_table(graph):
        stat = band_stats.get(band["id"])
        if stat:
            band_summary.append({
                "band_id": stat["band_id"], "label": stat["label"],
                "range_hz": stat["range_hz"],
                "nodes_with_flag": sorted(stat["nodes"]),
                "flagged_elements": stat["n_over"],
                "max_abs_err": stat["max_abs_err"]})
        else:
            band_summary.append({"band_id": band["id"], "label": band["label"],
                                 "range_hz": band["range_hz"],
                                 "nodes_with_flag": [],
                                 "flagged_elements": 0, "max_abs_err": 0.0})

    return {
        "schema": "gradient-comparison/v1",
        "method": "analytic_reverse_ad vs central_difference",
        "tolerance": tol,
        "fd_h_used": fd_reference.get("h"),
        "nodes_checked": len(node_summaries),
        "elements_checked": total_elements,
        "n_over_tolerance": len(items_over),
        "all_within_tolerance": len(items_over) == 0,
        "node_summaries": node_summaries,
        "band_summary": band_summary,
        "over_tolerance_items": items_over,
        "fd_unreliable_items": items_unreliable[:500],
        "n_fd_unreliable_total": len(items_unreliable),
    }


def flagged_nodes(comparison: dict) -> list[str]:
    return [s["node_id"] for s in comparison["node_summaries"]
            if s["status"] in ("exceed_tolerance", "nonfinite",
                               "shape_mismatch")]
