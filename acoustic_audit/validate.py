"""Graph description parsing and structural/domain validation.

Validation produces structured issues carrying business error codes and the
operator/node identifier. Graphs with error-severity issues are skipped by
the pipeline (the error record is persisted).
"""
from __future__ import annotations

import numpy as np

from .config import ErrorCode, SCHEMA_VERSION
from .ops import OPS


REQUIRED_METADATA = ("room", "materials", "microphones")


def _issue(code: str, message: str, node_id: str | None = None,
           details: dict | None = None, severity: str = "error") -> dict:
    return {"code": code, "node_id": node_id, "message": message,
            "details": details or {}, "severity": severity}


def validate_graph(graph: dict) -> dict:
    """Validate a graph description.

    Returns ``{"schema_version", "valid", "issues", "warnings", "node_count"}``.
    """
    issues: list[dict] = []
    warnings: list[dict] = []

    if not isinstance(graph, dict):
        return {"schema_version": None, "valid": False,
                "issues": [_issue(ErrorCode.SCHEMA, "图描述不是 JSON 对象")],
                "warnings": [], "node_count": 0}

    version = graph.get("schema_version") or graph.get("format")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        issues.append(_issue(ErrorCode.EMPTY_GRAPH,
                             "图中没有任何节点（nodes 为空或缺失）"))
        return {"schema_version": version, "valid": False,
                "issues": issues, "warnings": warnings, "node_count": 0}

    node_ids: set[str] = set()
    by_id: dict[str, dict] = {}
    for raw in nodes:
        if not isinstance(raw, dict):
            issues.append(_issue(ErrorCode.SCHEMA, "节点描述不是对象"))
            continue
        nid = raw.get("id")
        if not isinstance(nid, str) or not nid:
            issues.append(_issue(ErrorCode.SCHEMA, "节点缺少字符串标识 id"))
            continue
        if nid in node_ids:
            issues.append(_issue(ErrorCode.SCHEMA, f"节点 id 重复: {nid}", nid))
        node_ids.add(nid)
        by_id[nid] = raw

    # Metadata completeness (warnings only; graph math does not need it).
    for key in REQUIRED_METADATA:
        if key not in graph:
            warnings.append(_issue(ErrorCode.SCHEMA,
                                   f"图描述缺少声学元数据段 '{key}'",
                                   severity="warning"))

    # Per-node checks.
    for nid, node in by_id.items():
        op = node.get("op")
        if op not in OPS:
            issues.append(_issue(ErrorCode.UNKNOWN_OP,
                                 f"未知算子类型: {op!r}，不在算子注册表中", nid,
                                 {"op": op}))
            continue

        inputs = node.get("inputs", [])
        if not isinstance(inputs, list) or not all(isinstance(i, str) for i in inputs):
            issues.append(_issue(ErrorCode.SCHEMA,
                                 "inputs 必须是节点 id 字符串列表", nid))
            inputs = []

        shape = node.get("shape")
        if not isinstance(shape, list) or not shape:
            issues.append(_issue(ErrorCode.SHAPE_POSITIVE,
                                 "节点缺少非空 shape 声明", nid, {"shape": shape}))
        else:
            for dim in shape:
                if not isinstance(dim, int) or isinstance(dim, bool) or dim <= 0:
                    issues.append(_issue(
                        ErrorCode.SHAPE_POSITIVE,
                        f"形状维度必须为正整数，发现 {dim!r}", nid,
                        {"shape": shape}))

        # Reference closure for input edges.
        for ref in inputs:
            if ref not in node_ids:
                issues.append(_issue(
                    ErrorCode.REF_CLOSURE,
                    f"输入引用 {ref!r} 不存在于节点集合中（引用未闭合）", nid,
                    {"missing_ref": ref, "inputs": inputs}))

        # Leaf value / declared shape consistency.
        if op in ("constant", "parameter"):
            if "value" not in node:
                issues.append(_issue(ErrorCode.SCHEMA,
                                     f"{op} 叶子节点缺少 value", nid))
            else:
                try:
                    arr = np.asarray(node["value"], dtype=np.float64)
                    if isinstance(shape, list) and all(
                            isinstance(d, int) and d > 0 for d in shape):
                        if tuple(arr.shape) != tuple(shape):
                            issues.append(_issue(
                                ErrorCode.SHAPE_MISMATCH,
                                f"叶子值形状 {arr.shape} 与声明 shape "
                                f"{tuple(shape)} 不一致", nid,
                                {"value_shape": list(arr.shape),
                                 "declared_shape": shape}))
                except (TypeError, ValueError) as exc:
                    issues.append(_issue(ErrorCode.SCHEMA,
                                         f"叶子 value 无法解析为数值张量: {exc}",
                                         nid))

        # Static log-domain check for log applied directly to a known leaf.
        if op == "element_log":
            for ref in inputs:
                ref_node = by_id.get(ref)
                if ref_node is not None and ref_node.get("op") in (
                        "constant", "parameter") and "value" in ref_node:
                    arr = np.asarray(ref_node["value"], dtype=np.float64)
                    bad = np.argwhere(arr <= 0.0)
                    if bad.size:
                        issues.append(_issue(
                            ErrorCode.LOG_DOMAIN,
                            "对数算子输入定义域非法：静态已知输入存在 <= 0 "
                            "的元素（要求严格大于 0）", nid,
                            {"log_node": nid, "input_node": ref,
                             "nonpositive_indices": bad[:20].tolist(),
                             "min": float(np.min(arr))}))

    # Output references.
    for out in graph.get("outputs", []):
        if out not in node_ids:
            issues.append(_issue(ErrorCode.REF_CLOSURE,
                                 f"输出引用 {out!r} 不存在于节点集合中",
                                 node_id=None, details={"output": out}))

    # Optional check policy.
    check = graph.get("check")
    if check is not None:
        for key in ("rtol", "atol", "fd_step"):
            if key in check:
                try:
                    if float(check[key]) <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    issues.append(_issue(ErrorCode.SCHEMA,
                                         f"check.{key} 必须为正数",
                                         details={"value": check[key]}))

    error_count = sum(1 for i in issues if i["severity"] == "error")
    return {"schema_version": version or SCHEMA_VERSION,
            "valid": error_count == 0,
            "issues": issues, "warnings": warnings,
            "node_count": len(nodes)}


def topological_order(graph: dict) -> list[str]:
    """Stable Kahn topological order preserving the authored node order."""
    nodes = graph["nodes"]
    order_index = {n["id"]: i for i, n in enumerate(nodes)}
    ids = [n["id"] for n in nodes]
    by_id = {n["id"]: n for n in nodes}
    indeg = {nid: 0 for nid in ids}
    consumers: dict[str, list[str]] = {nid: [] for nid in ids}
    for n in nodes:
        for ref in n.get("inputs", []):
            if ref in by_id:
                indeg[n["id"]] += 1
                consumers[ref].append(n["id"])
    ready = [nid for nid in ids if indeg[nid] == 0]
    order: list[str] = []
    while ready:
        # Smallest authored index first => deterministic tie breaking.
        ready.sort(key=lambda x: order_index[x])
        nid = ready.pop(0)
        order.append(nid)
        for child in consumers[nid]:
            indeg[child] -= 1
            if indeg[child] == 0:
                ready.append(child)
    if len(order) != len(ids):
        raise ValueError("计算图存在环，无法拓扑排序")
    return order
