"""Independent central-difference reference gradients.

This module does NOT use the reverse-mode ledger code. For every node it
perturbs each element of the node's cached tensor, re-executes the whole
graph forward with the injected value, and applies the central difference

    dL/d v[i] ~= (L(v + d) - L(v - d)) / (2 d).

Two modes are provided:

* ``fixed``  : canonical relative step ``h*|v_i|`` (zero elements use the
               node max scale); used by the h-sweep attribution and the
               finite-precision stress sample;
* ``adaptive`` (default for the main audit): a ladder of steps around
  ``h*max(|v_i|, rms(v))`` is evaluated and the rung minimizing an estimated
  total error (central-difference truncation jump + float roundoff) is
  selected. Elements with no finite quotient are recorded as unreliable.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from .config import DEFAULT_CHECK_TOL, REFERENCE_DIR
from .graphio import dump_json, load_json, arrays_to_nested
from .forward import evaluate
from .errors import GraphAuditError


def _step_sizes(values: np.ndarray, h: float) -> np.ndarray:
    abs_values = np.abs(values)
    typical = float(np.max(abs_values)) if values.size else 1.0
    if not np.isfinite(typical) or typical <= 0.0:
        typical = 1.0
    return h * np.where(abs_values > 0.0, abs_values, typical)


def _scalar_loss(graph: dict, overrides: dict[str, np.ndarray],
                 sink_id: str) -> float:
    result = evaluate(graph, overrides=overrides)
    return float(np.reshape(result.values[sink_id], -1)[0])


def _central_quotient(graph: dict, node_id: str, base_value: np.ndarray,
                      index: tuple, delta: float, sink_id: str):
    """Return ``(quotient, info)``; info is ``(lp, lm)`` or an error tag."""
    plus = base_value.copy()
    minus = base_value.copy()
    plus[index] += delta
    minus[index] -= delta
    try:
        loss_plus = _scalar_loss(graph, {node_id: plus}, sink_id)
        loss_minus = _scalar_loss(graph, {node_id: minus}, sink_id)
    except GraphAuditError as exc:
        return None, f"domain_error:{exc.code}"
    except (FloatingPointError, ValueError):  # pragma: no cover
        return None, "eval_error"
    if not (np.isfinite(loss_plus) and np.isfinite(loss_minus)):
        return np.nan, "nonfinite_loss"
    return (loss_plus - loss_minus) / (2.0 * delta), (loss_plus, loss_minus)


def fd_gradient_for_node(graph: dict, node_id: str, h: float,
                         base_values: dict[str, np.ndarray] | None = None,
                         sink_id: str | None = None,
                         quality: dict | None = None,
                         mode: str = "adaptive") -> np.ndarray:
    """Central-difference gradient of the scalar sink w.r.t. one node tensor."""
    sink_id = sink_id or graph.get("sink") or graph["outputs"][0]
    by_id = {n["id"]: n for n in graph["nodes"]}
    node = by_id[node_id]
    if base_values is not None and node_id in base_values:
        base_value = np.asarray(base_values[node_id], dtype=np.float64)
    else:
        base_result = evaluate(graph)
        base_value = base_result.values[node_id]

    if node_id == sink_id:
        if quality is not None:
            quality[node_id] = {"h": h, "mode": "sink_identity",
                                "elements": int(base_value.size),
                                "reliable_elements": int(base_value.size),
                                "unreliable_indices": [],
                                "nonfinite_indices": [],
                                "domain_error_indices": []}
        return np.ones_like(base_value)

    if mode == "fixed":
        return _fixed_gradient(graph, node_id, base_value, h, sink_id, quality)
    return _adaptive_gradient(graph, node_id, base_value, h, sink_id, quality)


def _fixed_gradient(graph: dict, node_id: str, base_value: np.ndarray,
                    h: float, sink_id: str,
                    quality: dict | None) -> np.ndarray:
    steps = _step_sizes(base_value, h)
    gradient = np.empty_like(base_value, dtype=np.float64)
    nonfinite = []
    invisible = []
    for index in np.ndindex(base_value.shape):
        delta = float(steps[index])
        quotient, info = _central_quotient(
            graph, node_id, base_value, index, delta, sink_id)
        if isinstance(info, str):
            gradient[index] = np.nan
            nonfinite.append(list(index))
            continue
        loss_plus, loss_minus = info
        if not np.isfinite(quotient):
            gradient[index] = quotient
            nonfinite.append(list(index))
        elif loss_plus == loss_minus:
            # Perturbation invisible at float64 resolution (step too small
            # relative to downstream scales).
            gradient[index] = 0.0
            invisible.append(list(index))
        else:
            gradient[index] = quotient
    if quality is not None:
        quality[node_id] = {
            "h": h, "mode": "fixed_relative",
            "elements": int(base_value.size),
            "reliable_elements": int(base_value.size - len(nonfinite)
                                     - len(invisible)),
            "unreliable_indices": invisible,
            "nonfinite_indices": nonfinite,
            "domain_error_indices": [],
            "step_rule": "h*|v_i| with fallback h*max|v| for zero elements"}
    return gradient


def _adaptive_gradient(graph: dict, node_id: str, base_value: np.ndarray,
                        h: float, sink_id: str,
                        quality: dict | None) -> np.ndarray:
    node_max = float(np.max(np.abs(base_value))) if base_value.size else 1.0
    node_rms = float(np.sqrt(np.mean(base_value ** 2))) if base_value.size else 1.0
    if not np.isfinite(node_max) or node_max <= 0:
        node_max = 1.0
    if not np.isfinite(node_rms) or node_rms <= 0:
        node_rms = node_max
    try:
        loss0 = _scalar_loss(graph, {}, sink_id)
    except GraphAuditError:
        loss0 = 0.0
    roundoff_coeff = 2e-13 * max(1.0, abs(loss0) / 873.0)
    ladder_mults = [1e-4, 1e-3, 1e-2, 1e-1, 1.0, 10.0]

    gradient = np.empty_like(base_value, dtype=np.float64)
    unreliable = []
    nonfinite = []
    domain_errors = []
    step_used = {}
    for index in np.ndindex(base_value.shape):
        vi = float(base_value[index])
        anchor = h * max(abs(vi), node_rms)
        relative_anchor = h * abs(vi)
        deltas = {anchor * mult for mult in ladder_mults}
        if relative_anchor > 0:
            deltas.update(relative_anchor * m for m in (1e-2, 1.0, 1e2))
        attempts = []
        for delta in sorted(deltas):
            if not np.isfinite(delta) or delta <= 0:
                continue
            quotient, info = _central_quotient(
                graph, node_id, base_value, index, float(delta), sink_id)
            if isinstance(info, str):
                if info.startswith("domain_error"):
                    domain_errors.append(list(index))
                continue
            if not np.isfinite(quotient):
                nonfinite.append(list(index))
                continue
            attempts.append((float(delta), float(quotient)))

        if not attempts:
            gradient[index] = np.nan
            unreliable.append(list(index))
            continue

        best_pos = 0
        best_score = np.inf
        for pos, (delta, quotient) in enumerate(attempts):
            roundoff_est = roundoff_coeff / delta
            trunc_est = abs(quotient - attempts[pos - 1][1]) if pos > 0 else 0.0
            score = trunc_est + roundoff_est
            if score < best_score:
                best_score = score
                best_pos = pos
        chosen_delta, chosen_q = attempts[best_pos]
        gradient[index] = chosen_q
        step_used[str(index)] = chosen_delta
        if best_pos == 0 and best_score > 1e-6 * max(1.0, abs(chosen_q)):
            unreliable.append(list(index))

    if quality is not None:
        quality[node_id] = {
            "h": h,
            "mode": "adaptive_ladder",
            "node_max_abs": node_max,
            "node_rms": node_rms,
            "elements": int(base_value.size),
            "reliable_elements": int(base_value.size
                                     - len({tuple(i) for i in unreliable})
                                     - len({tuple(i) for i in nonfinite})),
            "unreliable_indices": unreliable,
            "nonfinite_indices": nonfinite,
            "domain_error_indices": domain_errors[:50],
            "step_ladder_multipliers": ladder_mults,
            "selector": "min(roundoff_coeff/delta + |q_k-q_{k-1}|)",
            "steps_used_sample": dict(list(step_used.items())[:20]),
        }
    return gradient


def compute_all_fd_gradients(graph: dict, h: float | None = None,
                            base_result=None,
                            node_ids: list[str] | None = None) -> dict:
    """Compute FD reference gradients for every node (or a subset)."""
    check = graph.get("check", {}) or {}
    if h is None:
        h = float(check.get("fd_step", DEFAULT_CHECK_TOL["fd_step"]))
    mode = "fixed" if check.get("step_mode") == "fixed" else "adaptive"
    sink_id = graph.get("sink") or graph["outputs"][0]
    base_values = base_result.values if base_result is not None else None
    ids = node_ids or [n["id"] for n in graph["nodes"]]

    gradients = {}
    per_node = {}
    quality = {}
    for nid in ids:
        grad = fd_gradient_for_node(graph, nid, h, base_values=base_values,
                                   sink_id=sink_id, quality=quality, mode=mode)
        gradients[nid] = arrays_to_nested(grad)
        finite_grad = grad[np.isfinite(grad)]
        per_node[nid] = {
            "shape": list(grad.shape),
            "max_abs": float(np.max(np.abs(finite_grad)))
            if finite_grad.size else 0.0,
            "has_nonfinite": bool((~np.isfinite(grad)).any()),
            "n_unreliable": len(quality.get(nid, {}).get(
                "unreliable_indices", [])),
            "n_nonfinite": len(quality.get(nid, {}).get(
                "nonfinite_indices", [])),
        }
    return {
        "schema": "fd-reference-gradient/v1",
        "method": "central_difference",
        "h": h,
        "step_mode": mode,
        "step_rule": ("fixed relative h*|v_i|" if mode == "fixed" else
                      "adaptive ladder with error-minimizing rung selection"),
        "sink_node": sink_id,
        "note": "独立于反向自动微分：逐元素扰动节点张量并整图重前向",
        "per_node": per_node,
        "fd_quality": quality,
        "gradients": gradients,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Central-difference reference "
                                                 "gradient checker")
    parser.add_argument("--graph", required=True, help="graph JSON path")
    parser.add_argument("--out", default=None, help="output JSON path")
    parser.add_argument("--h", type=float, default=None)
    parser.add_argument("--mode", choices=["adaptive", "fixed"],
                        default=None)
    args = parser.parse_args(argv)

    graph = load_json(args.graph)
    if args.mode:
        graph.setdefault("check", {})["step_mode"] = args.mode
    reference = compute_all_fd_gradients(graph, h=args.h)
    out = Path(args.out) if args.out else (
        REFERENCE_DIR / f"fd_gradients_{Path(args.graph).stem}.json")
    dump_json(out, reference)
    print(f"FD reference gradients ({len(reference['gradients'])} nodes, "
          f"h={reference['h']}, mode={reference['step_mode']}) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
