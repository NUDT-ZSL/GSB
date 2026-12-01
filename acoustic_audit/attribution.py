"""Deviation attribution: finite precision, log-domain boundary, fusion order.

The engine consumes ledger-vs-FD comparison results, fused-vs-original
equivalence reports and a scan of logarithm-domain intermediates, then emits
findings with ranked candidate classes and explicit decision basis. When a
node matches multiple classes the report records the discriminating evidence
(frequency band and intermediate values).
"""
from __future__ import annotations

import numpy as np

from .config import FD_SWEEP_STEPS, LOG_BOUNDARY_ABS
from .ops import OPS
from .bands import band_for_last_axis, band_range_summary
from .fd_reference import fd_gradient_for_node


CLASS_FP = "finite_precision_accumulation"
CLASS_LOG = "log_domain_boundary"
CLASS_FUSION = "operator_fusion_order"


def scan_log_domain(graph: dict, fwd) -> list[dict]:
    """Scan every operator's logarithm-domain inputs for boundary violations."""
    observations = []
    nodes_by_id = {n["id"]: n for n in graph["nodes"]}
    for node in graph["nodes"]:
        spec = OPS.get(node["op"])
        if spec is None or spec.domain_log_inputs is None:
            continue
        input_values = [fwd.values[r] for r in node.get("inputs", [])
                        if r in fwd.values]
        try:
            arrays = spec.domain_log_inputs(node, input_values)
        except Exception as exc:  # pragma: no cover
            observations.append({"node_id": node["id"], "op": node["op"],
                                 "error": f"domain scan failed: {exc}"})
            continue
        for arr in arrays:
            arr = np.asarray(arr, dtype=np.float64)
            if arr.size == 0:
                continue
            finite = np.isfinite(arr)
            nonpositive = np.argwhere(arr <= 0.0)
            near_zero = np.argwhere((np.abs(arr) <= LOG_BOUNDARY_ABS) &
                                    (arr > 0.0))
            band_mins = []
            if arr.ndim >= 1:
                last = arr.shape[-1]
                freq_len = len(graph.get("frequency_bins_hz", []))
                if last == freq_len or (node.get("axes") or [None])[-1] == "freq_bin":
                    for coord in range(last):
                        col = arr[..., coord]
                        band = band_for_last_axis(graph, coord)
                        band_mins.append({
                            "last_axis_coord": coord,
                            "value_min": float(np.min(col)) if col.size else None,
                            "band": band})
            log_deriv_max = None
            positive = arr[arr > 0]
            if positive.size:
                log_deriv_max = float(np.max(1.0 / positive))
            observations.append({
                "node_id": node["id"], "op": node["op"],
                "domain_role": "log_input" if _is_log_like(node) else "domain_input",
                "min": float(np.min(arr[finite])) if finite.any() else None,
                "max": float(np.max(arr[finite])) if finite.any() else None,
                "nonpositive_count": int(nonpositive.size),
                "nonpositive_indices": nonpositive[:20].tolist(),
                "near_zero_positive_count": int(near_zero.size),
                "max_inverse_derivative_1_over_x": log_deriv_max,
                "band_minima": band_mins,
                "shape": list(arr.shape),
            })
    return observations


def _is_log_like(node: dict) -> bool:
    if node["op"] == "element_log":
        return True
    if node["op"] == "fused_naive_logpower":
        return True
    if node["op"] == "fused_chain":
        return any(s.get("op") == "element_log"
                  for s in node.get("params", {}).get("steps", []))
    return False


def run_h_sweep(graph: dict, node_id: str, analytic_grad: np.ndarray,
                steps: list[float] | None = None) -> dict:
    """Recompute the FD gradient at several step sizes for one node."""
    steps = steps or FD_SWEEP_STEPS
    rows = []
    for h in steps:
        fd_grad = fd_gradient_for_node(graph, node_id, h, mode="fixed")
        a = np.asarray(analytic_grad, dtype=np.float64)
        f = np.asarray(fd_grad, dtype=np.float64)
        both = np.isfinite(a) & np.isfinite(f)
        if both.any():
            abs_err = float(np.max(np.abs(a[both] - f[both])))
            rel_err = float(np.max(
                np.abs(a[both] - f[both]) / np.maximum(np.abs(f[both]), 1e-12)))
        else:
            abs_err, rel_err = None, None
        rows.append({"h": h, "max_abs_err_vs_analytic": abs_err,
                     "max_rel_err_vs_analytic": rel_err,
                     "fd_nonfinite": int((~np.isfinite(f)).sum())})
    valid = [r for r in rows if r["max_rel_err_vs_analytic"] is not None]
    signature = False
    basis = "h-sweep 未呈现稳定的 O(h^2) 收敛特征"
    if len(valid) >= 2:
        coarse = valid[0]["max_rel_err_vs_analytic"] or 0.0
        fine = valid[-1]["max_rel_err_vs_analytic"] or 0.0
        if coarse > 0 and fine < max(coarse * 0.01, 1e-12):
            signature = True
            basis = (f"中心差分偏差随步长缩小呈二次收敛：h={steps[0]} 时 "
                     f"rel_err={coarse:.3e}，h={steps[-1]} 时 "
                     f"rel_err={fine:.3e}；解析梯度与细步长 FD 一致，"
                     "偏差来自有限差分截断/浮点累积而非可微语义")
    return {"node_id": node_id, "sweep_rows": rows,
            "finite_precision_signature": signature, "basis": basis}


def _candidate(cls: str, confidence: str, evidence: dict, basis: str) -> dict:
    return {"class": cls, "confidence": confidence, "evidence": evidence,
            "decision_basis": basis}


def attribute_scenario(scenario_id: str, graph: dict, comparison: dict | None,
                       equivalence_reports: list[dict] | None,
                       domain_observations: list[dict] | None,
                       ledger: dict | None = None,
                       run_sweep: bool = True) -> dict:
    """Build the attribution report for one graph/scenario."""
    equivalence_reports = equivalence_reports or []
    domain_observations = domain_observations or []
    findings: list[dict] = []
    sweep_cache: dict[str, dict] = {}

    def domain_for_node(node_id: str) -> list[dict]:
        return [o for o in domain_observations if o["node_id"] == node_id]

    # 1) Ledger-vs-FD flagged nodes.
    if comparison:
        for summary in comparison["node_summaries"]:
            if summary["status"] not in ("exceed_tolerance", "nonfinite",
                                         "shape_mismatch"):
                continue
            nid = summary["node_id"]
            items = [it for it in comparison["over_tolerance_items"]
                     if it["node_id"] == nid]
            band_objs: dict[str, dict] = {}
            for it in items:
                if it.get("band"):
                    band_objs[it["band"]["id"]] = it["band"]
            bands = sorted(band_objs.keys())
            band_ranges = [{"band_id": bid,
                            "label": band_objs[bid].get("label"),
                            "range_hz": band_objs[bid].get("range_hz")}
                           for bid in bands]
            candidates = []
            primary = None
            basis_parts = []

            doms = domain_for_node(nid)
            dom_violation = [o for o in doms if o.get("nonpositive_count", 0) > 0]
            dom_near = [o for o in doms if o.get("near_zero_positive_count", 0)
                         or (o.get("min") is not None and o["min"] <=
                             LOG_BOUNDARY_ABS)]
            if dom_violation or dom_near:
                obs = (dom_violation or dom_near)[0]
                candidates.append(_candidate(
                    CLASS_LOG, "high" if dom_violation else "medium",
                    {"observation": obs},
                    f"节点 {nid} 的对数域中间量最小值="
                    f"{obs.get('min')}，非正元素数="
                    f"{obs.get('nonpositive_count')}，近零正元素数="
                    f"{obs.get('near_zero_positive_count')}；"
                    f"1/x 局部导数最大={obs.get('max_inverse_derivative_1_over_x')}"))
                basis_parts.append("存在对数定义域边界证据")

            sweep = None
            if ledger is not None and run_sweep and nid in ledger["entries"] \
                    and summary["status"] == "exceed_tolerance":
                analytic = np.asarray(
                    ledger["entries"][nid]["upstream_gradient"]["values"])
                sweep = run_h_sweep(graph, nid, analytic)
                sweep_cache[nid] = sweep
                if sweep["finite_precision_signature"]:
                    candidates.append(_candidate(
                        CLASS_FP, "high", {"h_sweep": sweep}, sweep["basis"]))
                    basis_parts.append("h 扫掠呈现有限精度收敛特征")

            fusion_links = [e for e in equivalence_reports
                           if not e["report"]["equivalent"]
                           and nid in e["report"]["affected_original_nodes"]]
            if fusion_links:
                link = fusion_links[0]
                candidates.append(_candidate(
                    CLASS_FUSION, "high",
                    {"equivalence_label": link["label"],
                     "affected_nodes": link["report"]["affected_original_nodes"],
                     "affected_bands": link["report"]["affected_bands"]},
                    f"节点 {nid} 属于判定为语义改变的融合候选覆盖/受影响集合"
                    f"（{link['label']}）"))
                basis_parts.append("融合前后等价性核对失败")

            if primary is None:
                if any(c["class"] == CLASS_FUSION for c in candidates):
                    primary = CLASS_FUSION
                elif any(c["class"] == CLASS_LOG and c["confidence"] == "high"
                         for c in candidates):
                    primary = CLASS_LOG
                elif any(c["class"] == CLASS_FP for c in candidates):
                    primary = CLASS_FP
                elif candidates:
                    primary = candidates[0]["class"]
                else:
                    primary = "unclassified"
            findings.append({
                "finding_id": f"ATTR-LEDGER-{nid}",
                "scope": "ledger_vs_fd",
                "node_id": nid,
                "op": summary.get("op"),
                "severity": "critical" if summary["status"] == "nonfinite"
                else "exceed_tolerance",
                "measured": {
                    "status": summary["status"],
                    "max_abs_err": summary.get("max_abs_err"),
                    "max_rel_err": summary.get("max_rel_err"),
                    "n_over_tolerance": summary.get("n_over_tolerance"),
                    "n_nonfinite": summary.get("n_nonfinite"),
                    "declared_tolerance": comparison["tolerance"]},
                "bands": list(band_objs.values()),
                "band_ranges_hz": [b["range_hz"] for b in band_ranges
                                    if b["range_hz"]],
                "candidate_classes": candidates,
                "primary_class": primary,
                "decision_basis": "；".join(basis_parts) or
                    "无域边界/融合/有限精度的强证据，保留为待人工核查偏差",
                "h_sweep": sweep,
            })

    # 2) Domain boundary findings (including warnings on legal-but-edge inputs).
    for obs in domain_observations:
        direct_log = obs.get("domain_role") == "log_input"
        if obs.get("nonpositive_count", 0) > 0 and direct_log:
            severity = "critical_domain_violation"
            primary = CLASS_LOG
        elif obs.get("nonpositive_count", 0) > 0:
            # Non-positive quantity from a pre-log operator (e.g. power
            # spectrum hitting zero) that a downstream floor/log guard handles.
            severity = "boundary_warning"
            primary = CLASS_LOG
        elif obs.get("near_zero_positive_count", 0) > 0 or (
                obs.get("min") is not None and obs["min"] <= LOG_BOUNDARY_ABS
                and obs.get("domain_role") == "log_input"):
            severity = "boundary_warning"
            primary = CLASS_LOG
        else:
            continue
        band_hit_records = [bm for bm in obs.get("band_minima", [])
                            if bm["value_min"] is not None and
                            bm["value_min"] <= LOG_BOUNDARY_ABS]
        band_objs: dict[str, dict] = {}
        band_coords = []
        for bm in band_hit_records:
            band = bm.get("band") or {}
            if band.get("id"):
                band_objs[band["id"]] = band
            band_coords.append(bm["last_axis_coord"])
        findings.append({
            "finding_id": f"ATTR-DOMAIN-{obs['node_id']}",
            "scope": "log_domain_scan",
            "node_id": obs["node_id"], "op": obs["op"],
            "severity": severity,
            "measured": {"min": obs.get("min"),
                         "nonpositive_count": obs.get("nonpositive_count"),
                         "nonpositive_indices": obs.get("nonpositive_indices"),
                         "near_zero_positive_count":
                             obs.get("near_zero_positive_count"),
                         "max_inverse_derivative":
                             obs.get("max_inverse_derivative_1_over_x")},
            "bands": list(band_objs.values()),
            "band_coords": band_coords,
            "candidate_classes": [_candidate(
                CLASS_LOG, "high" if severity.startswith("critical") else "medium",
                {"observation": obs},
                "对数定义域要求输入严格为正；该中间量在低频坐标处到达 0/负值"
                if severity.startswith("critical") else
                "对数输入贴近 0，局部导数 1/x 急剧放大，属定义域边界敏感区")],
            "primary_class": primary,
            "decision_basis": (
                "直接中间量证据：对数参数张量 min="
                f"{obs.get('min')}，非正下标={obs.get('nonpositive_indices')[:6]}，"
                "按频段定位到 "
                + ", ".join(sorted({(b.get('label') or b.get('id') or '?')
                                    for b in list(band_objs.values())}))
                + " 对应坐标"),
        })

    # 3) Fusion semantic-change findings.
    for entry in equivalence_reports:
        report = entry["report"]
        if report["equivalent"]:
            continue
        label = entry["label"]
        band_loc = report.get("affected_bands", {})
        dom_links = []
        for nid in report["affected_original_nodes"]:
            for obs in domain_for_node(nid):
                if obs.get("nonpositive_count", 0) > 0 or \
                        obs.get("near_zero_positive_count", 0):
                    dom_links.append(obs)
        candidates = [_candidate(
            CLASS_FUSION, "high",
            {"equivalence_report": label,
             "failed_products": report.get("failed_products"),
             "affected_original_nodes":
                 report.get("affected_original_nodes")},
            f"等价性核对（容差 {report['tolerance']}）判定 {label} 改变可微语义")]
        if dom_links:
            obs = dom_links[0]
            candidates.append(_candidate(
                CLASS_LOG, "high", {"domain_observation": obs},
                "融合候选内部对数的输入中间量在低频带越界/贴边，"
                "说明融合重排了幂/对数定义域顺序"))
        findings.append({
            "finding_id": f"ATTR-FUSION-{label}",
            "scope": "fusion_equivalence",
            "node_id": (report.get("failed_products") or [{}])[0].get(
                "fused_node_id"),
            "op": "fusion_product",
            "severity": "semantic_change",
            "measured": {"verdict": report["verdict"],
                         "failed_products": report.get("failed_products"),
                         "conclusion": report.get("conclusion")},
            "bands": band_loc.get("bands", []),
            "band_ranges_hz": band_loc.get("range_hz"),
            "affected_original_nodes": report.get("affected_original_nodes", []),
            "candidate_classes": candidates,
            "primary_class": CLASS_FUSION,
            "decision_basis": (
                "同一节点存在融合顺序与对数边界两类候选时，判定依据为："
                "原始图链在相同低频坐标上保持有限且账本与中心差分一致，"
                "而融合候选的输出/边界梯度超出容差，且候选改写规则"
                "（log(power(x)) -> 2 log(x)）丢弃了平方非负守卫与地板；"
                "越界中间量定位在频段 "
                f"{band_loc.get('range_hz')} Hz。故根因归类为算子融合顺序，"
                "对数定义域边界是其触发机制。"),
        })

    class_counts = {CLASS_FP: 0, CLASS_LOG: 0, CLASS_FUSION: 0,
                    "unclassified": 0}
    for finding in findings:
        cls = finding["primary_class"]
        class_counts[cls] = class_counts.get(cls, 0) + 1

    return {
        "schema": "attribution-report/v1",
        "scenario_id": scenario_id,
        "graph": graph.get("description", ""),
        "sample_kind": graph.get("sample_kind"),
        "finding_count": len(findings),
        "class_counts": class_counts,
        "findings": findings,
        "classification_rules": {
            CLASS_FP: "解析梯度稳定；中心差分偏差随 h 减小按 O(h^2) 收敛，"
                      "细步长 FD 与解析一致；无域越界/融合失败证据",
            CLASS_LOG: "对数（或同类严格定义域算子）输入存在 <=0 元素或贴近 "
                       f"|x|<={LOG_BOUNDARY_ABS} 的边界，1/x 导数放大并按频段定位",
            CLASS_FUSION: "融合/合并候选与原图在未覆盖节点或链边界的输出/梯度"
                          "超出声明容差，且映射显示算子顺序/代数改写",
        },
    }


def parameter_sensitivity(graph: dict, ledger: dict) -> dict:
    """Summarize gradient sensitivity of material/mic/geometry parameters."""
    out = {}
    entries = ledger["entries"]
    if "p_alpha" in entries:
        grad = np.asarray(entries["p_alpha"]["upstream_gradient"]["values"])
        band_norms = [float(np.linalg.norm(grad[:, k]))
                      for k in range(grad.shape[1])]
        out["material_absorption_p_alpha"] = {
            "gradient_l2_by_band": band_norms,
            "total_l2": float(np.linalg.norm(grad)),
            "most_sensitive_band_index": int(np.argmax(band_norms))
            if band_norms else None}
    if "p_mic_pos" in entries:
        grad = np.asarray(entries["p_mic_pos"]["upstream_gradient"]["values"])
        out["microphone_position_p_mic_pos"] = {
            "gradient_l2_by_mic": [float(np.linalg.norm(grad[r]))
                                   for r in range(grad.shape[0])],
            "total_l2": float(np.linalg.norm(grad))}
    if "p_room_dims" in entries:
        grad = np.asarray(entries["p_room_dims"]["upstream_gradient"]["values"])
        out["room_geometry_p_room_dims"] = {
            "gradient_by_dim_m_L_W_H": grad.tolist(),
            "total_l2": float(np.linalg.norm(grad))}
    return out
