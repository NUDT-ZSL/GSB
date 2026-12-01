"""Reverse-mode automatic differentiation producing the gradient ledger.

The ledger records, for every node:

* ``upstream_gradient``  : accumulated adjoint dL / d(node output);
* ``local_derivatives``  : per-edge local derivative data evaluated at the
                           cached forward values;
* ``propagated_gradients``: the VJP contribution sent to each input;
* ``contrib_sources``    : consumer nodes that contributed to the adjoint;
* ``reverse_paths``      : all forward dependency paths from the node to the
                           scalar sink (full derivational provenance);
* ``band_gradients``     : per-band slices for frequency-axis tensors.
"""
from __future__ import annotations

import numpy as np

from .ops import OPS
from .validate import topological_order
from .bands import band_table, band_for_last_axis
from .graphio import arrays_to_nested


def _zeros_like_shape(shape: list[int]) -> np.ndarray:
    return np.zeros(tuple(int(d) for d in shape), dtype=np.float64)


def _band_gradients(graph: dict, node: dict, grad: np.ndarray) -> dict | None:
    axes = node.get("axes") or []
    if grad.ndim < 1:
        return None
    last_axis_is_freq = bool(axes and axes[-1] in ("freq_bin", "band"))
    freq_len = len(graph.get("frequency_bins_hz", []))
    band_len = len(graph.get("band_centers_hz", []))
    if not last_axis_is_freq:
        if freq_len and grad.shape[-1] == freq_len:
            last_axis_is_freq = True
        elif band_len and grad.shape[-1] == band_len:
            last_axis_is_freq = True
    if not last_axis_is_freq:
        return None
    table = band_table(graph)
    out = {}
    for band in table:
        coords = band["bin_indices"] if band["bin_indices"] else [band["index"]]
        if coords and max(coords) < grad.shape[-1]:
            slices = [slice(None)] * grad.ndim
            slices[-1] = coords
            part = grad[tuple(slices)]
            out[band["id"]] = {
                "label": band["label"],
                "range_hz": band["range_hz"],
                "bin_indices": coords,
                "values": arrays_to_nested(part),
                "l2_norm": float(np.linalg.norm(part)),
                "max_abs": float(np.max(np.abs(part))) if part.size else 0.0,
            }
    return out or None


def _all_paths_to_sink(graph: dict, sink_id: str) -> dict[str, list[list[str]]]:
    """All simple forward paths node -> ... -> sink (consumer edges)."""
    by_id = {n["id"]: n for n in graph["nodes"]}
    consumers: dict[str, list[str]] = {nid: [] for nid in by_id}
    for n in graph["nodes"]:
        for ref in n.get("inputs", []):
            if ref in by_id:
                consumers[ref].append(n["id"])
    paths: dict[str, list[list[str]]] = {}

    def dfs(start: str) -> list[list[str]]:
        if start in paths:
            return paths[start]
        if start == sink_id:
            paths[start] = [[sink_id]]
            return paths[start]
        result: list[list[str]] = []
        for child in consumers.get(start, []):
            for tail in dfs(child):
                result.append([start] + tail)
        paths[start] = result
        return result

    for nid in by_id:
        dfs(nid)
    return paths


def build_ledger(graph: dict, values: dict[str, np.ndarray],
                 sink_id: str | None = None) -> dict:
    """Run reverse AD and return the serializable gradient ledger."""
    sink_id = sink_id or graph.get("sink") or graph["outputs"][0]
    order = topological_order(graph)
    by_id = {n["id"]: n for n in graph["nodes"]}

    consumers: dict[str, list[str]] = {nid: [] for nid in by_id}
    for n in graph["nodes"]:
        for ref in n.get("inputs", []):
            if ref in by_id:
                consumers[ref].append(n["id"])

    grad: dict[str, np.ndarray] = {
        nid: _zeros_like_shape(n["shape"]) for nid, n in by_id.items()}
    grad[sink_id] = np.ones_like(values[sink_id], dtype=np.float64)

    edge_contrib: dict[tuple[str, str], np.ndarray] = {}
    ledger_entries: dict[str, dict] = {}

    paths = _all_paths_to_sink(graph, sink_id)

    for nid in reversed(order):
        node = by_id[nid]
        spec = OPS[node["op"]]
        g_out = grad[nid]
        input_ids = list(node.get("inputs", []))
        input_values = [values[ref] for ref in input_ids]
        out_value = values[nid]

        propagated = spec.vjp(node, input_values, out_value, g_out)
        for ref, g_in in zip(input_ids, propagated):
            g_in = np.asarray(g_in, dtype=np.float64)
            grad[ref] = grad[ref] + g_in
            edge_contrib[(nid, ref)] = g_in

        try:
            local_info = spec.local_info(node, input_values, out_value) \
                if spec.local_info else []
        except Exception as exc:  # pragma: no cover - descriptive only
            local_info = [{"kind": "local_info_unavailable", "error": str(exc)}]

        local_serializable = []
        for info in local_info:
            item = dict(info)
            if "values" in item and isinstance(item["values"], np.ndarray):
                item["values"] = arrays_to_nested(item["values"])
            local_serializable.append(item)

        propagated_serializable = [
            {"input_id": ref,
             "gradient_shape": list(np.asarray(g).shape),
             "values": arrays_to_nested(g)}
            for ref, g in zip(input_ids, propagated)
        ]

        contrib_sources = []
        for consumer_id in consumers[nid]:
            contribution = edge_contrib.get((consumer_id, nid))
            source_node = by_id[consumer_id]
            contrib_sources.append({
                "consumer_node": consumer_id,
                "consumer_op": source_node["op"],
                "edge": f"{nid} -> {consumer_id}",
                "contribution": arrays_to_nested(contribution)
                if contribution is not None else None,
                "contribution_l2_norm": float(
                    np.linalg.norm(contribution)) if contribution is not None
                    else None,
            })

        ledger_entries[nid] = {
            "node_id": nid,
            "op": node["op"],
            "shape": list(out_value.shape),
            "axes": node.get("axes", []),
            "upstream_gradient": {
                "shape": list(g_out.shape),
                "values": arrays_to_nested(g_out),
                "l2_norm": float(np.linalg.norm(g_out)),
                "max_abs": float(np.max(np.abs(g_out))) if g_out.size else 0.0,
                "has_nonfinite": bool((~np.isfinite(g_out)).any()),
            },
            "local_derivatives": local_serializable,
            "propagated_gradients": propagated_serializable,
            "contrib_sources": contrib_sources,
            "reverse_paths_to_sink": paths.get(nid, []),
            "band_gradients": _band_gradients(graph, node, g_out),
        }

    return {
        "schema": "gradient-ledger/v1",
        "seed": graph.get("seed"),
        "graph_description": graph.get("description", ""),
        "sink_node": sink_id,
        "objective": f"L = value of sink node {sink_id} (weighted scalar target)",
        "node_order_topological": order,
        "entries": ledger_entries,
    }


def ledger_gradient_array(ledger: dict, node_id: str) -> np.ndarray:
    return np.asarray(ledger["entries"][node_id]["upstream_gradient"]["values"],
                      dtype=np.float64)
