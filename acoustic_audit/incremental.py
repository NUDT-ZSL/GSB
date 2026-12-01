"""Incremental recomputation after material / microphone parameter changes.

Only the forward closure (descendants) of the changed parameter leaf is
re-evaluated; every other node reuses the cached tensor. The annotated ledger
records per node whether its forward value was recomputed or reused and the
source parameter change that invalidated it.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from .forward import evaluate
from .autodiff import build_ledger
from .validate import topological_order
from .graphio import arrays_to_nested


def detect_parameter_changes(base_graph: dict, variant_graph: dict) -> list[dict]:
    """Compare parameter/constant leaf values between two graph versions."""
    base_by_id = {n["id"]: n for n in base_graph["nodes"]}
    changes = []
    for node in variant_graph["nodes"]:
        nid = node["id"]
        base_node = base_by_id.get(nid)
        if base_node is None or "value" not in node or "value" not in base_node:
            continue
        old = np.asarray(base_node["value"], dtype=np.float64)
        new = np.asarray(node["value"], dtype=np.float64)
        if old.shape != new.shape or not np.array_equal(old, new):
            diff = np.abs(new - old)
            changed_indices = np.argwhere(old != new).tolist()
            changes.append({
                "node_id": nid,
                "param_kind": node.get("params", {}).get("param_kind")
                or node.get("param_kind"),
                "changed_element_indices": changed_indices[:50],
                "max_abs_delta": float(np.max(diff)) if diff.size else 0.0,
                "change_hint": node.get("change", {}),
            })
    return changes


def dirty_closure(graph: dict, changed_node_ids: list[str]) -> set[str]:
    order = topological_order(graph)
    by_id = {n["id"]: n for n in graph["nodes"]}
    dirty = set(changed_node_ids)
    for nid in order:
        if any(ref in dirty for ref in by_id[nid].get("inputs", [])):
            dirty.add(nid)
    return dirty


def shortest_dependency_paths(graph: dict, sources: list[str]) -> dict[str, list[str]]:
    """Shortest forward path from any changed source to each reachable node."""
    by_id = {n["id"]: n for n in graph["nodes"]}
    consumers: dict[str, list[str]] = {nid: [] for nid in by_id}
    for n in graph["nodes"]:
        for ref in n.get("inputs", []):
            if ref in by_id:
                consumers[ref].append(n["id"])
    paths: dict[str, list[str]] = {s: [s] for s in sources if s in by_id}
    queue = deque(sources)
    while queue:
        cur = queue.popleft()
        for child in consumers.get(cur, []):
            if child not in paths:
                paths[child] = paths[cur] + [child]
                queue.append(child)
    return paths


def run_incremental(base_graph: dict, base_fwd, base_ledger: dict,
                    variant_graph: dict, changes: list[dict],
                    label: str) -> dict:
    changed_ids = [c["node_id"] for c in changes]
    dirty = dirty_closure(variant_graph, changed_ids)
    paths = shortest_dependency_paths(variant_graph, changed_ids)

    new_fwd = evaluate(variant_graph, cached=base_fwd.values, dirty=dirty)
    new_ledger = build_ledger(variant_graph, new_fwd.values)

    annotation = {}
    gradient_deltas = {}
    for node in variant_graph["nodes"]:
        nid = node["id"]
        if nid in dirty:
            path = paths.get(nid, [nid])
            source = path[0] if path else nid
            annotation[nid] = {
                "forward_status": "recomputed",
                "recompute_source": source,
                "trigger_change": next((c for c in changes
                                        if c["node_id"] == source),
                                       {"node_id": source}),
                "dependency_path": path,
                "evaluation_source": new_fwd.sources.get(nid, "computed"),
            }
        else:
            annotation[nid] = {
                "forward_status": "reused_from_cache",
                "cache_key": f"forward_values:{nid}",
                "evaluation_source": new_fwd.sources.get(nid, "cache"),
                "recompute_source": None,
                "dependency_path": None,
            }
        if nid in base_ledger["entries"] and nid in new_ledger["entries"]:
            g_old = np.asarray(
                base_ledger["entries"][nid]["upstream_gradient"]["values"])
            g_new = np.asarray(
                new_ledger["entries"][nid]["upstream_gradient"]["values"])
            if g_old.shape == g_new.shape:
                gradient_deltas[nid] = {
                    "l2_delta": float(np.linalg.norm(g_new - g_old)),
                    "max_abs_delta": float(np.max(np.abs(g_new - g_old)))
                    if g_new.size else 0.0}

    reused = [nid for nid, a in annotation.items()
              if a["forward_status"] == "reused_from_cache"]
    recomputed = sorted(dirty)
    report = {
        "schema": "incremental-report/v1",
        "label": label,
        "changes": changes,
        "total_nodes": len(variant_graph["nodes"]),
        "recomputed_node_count": len(recomputed),
        "reused_node_count": len(reused),
        "recomputed_nodes": recomputed,
        "reused_nodes": sorted(reused),
        "per_node_recompute_annotation": annotation,
        "gradient_change_after_recompute": gradient_deltas,
        "correctness_check": _check_reuse_equality(base_fwd, new_fwd, dirty),
    }
    return {"report": report, "ledger": new_ledger, "forward": new_fwd}


def _check_reuse_equality(base_fwd, new_fwd, dirty: set[str]) -> dict:
    mismatches = []
    checked = 0
    for nid, value in base_fwd.values.items():
        if nid in dirty or nid not in new_fwd.values:
            continue
        checked += 1
        if not np.array_equal(value, new_fwd.values[nid]):
            mismatches.append(nid)
    return {"reused_nodes_checked": checked,
            "reused_value_mismatches": mismatches,
            "reuse_exact": len(mismatches) == 0}
