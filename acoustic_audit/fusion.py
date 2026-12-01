"""Element-wise operator fusion transform.

The tool's own fusion pass is deliberately conservative:

* it merges maximal linear runs of *unary element-wise* operators with
  static parameters;
* it never crosses domain-sensitive operators (``log`` / ``sqrt``) and never
  merges binary or cross-element operators (conv, matmul, reductions,
  geometry/RIR synthesis), recording an explicit keep reason for each;
* each fused product keeps the exact primitive sequence and therefore the
  same mathematical function and domain guards; its VJP composes the same
  local derivative rules.

The designer-style aggressive merge for the log-boundary sample is modeled
separately as a candidate graph (``fused_naive_logpower``) and judged by the
equivalence/attribution stages.
"""
from __future__ import annotations

import copy
from typing import Any

from .ops import OPS


FUSION_ID_PREFIX = "F"


def _expression_for_steps(steps: list[dict], input_name: str = "x") -> str:
    expr = input_name
    for step in steps:
        op = step["op"]
        params = step.get("params", {}) or {}
        if op == "element_scale":
            scale = params.get("scale", 1.0)
            expr = f"({expr} * {_fmt_const(scale)})"
        elif op == "element_add_const":
            bias = params.get("bias", 0.0)
            expr = f"({expr} + {_fmt_const(bias)})"
        elif op == "element_neg":
            expr = f"(-{expr})"
        elif op == "element_square":
            expr = f"({expr}^2)"
        elif op == "element_sqrt":
            expr = f"sqrt({expr})"
        elif op == "element_log":
            expr = f"ln({expr})"
        elif op == "element_exp":
            expr = f"exp({expr})"
        else:
            expr = f"{op}({expr})"
    return expr


def _fmt_const(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return f"vector[{len(value)}]"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _keep_reason(node: dict) -> str:
    op = node["op"]
    spec = OPS.get(op)
    if op in ("constant", "parameter"):
        return "叶子节点（静态值/可调参数），不属于可融合算子链"
    if spec is not None and spec.domain_sensitive:
        return (f"定义域敏感算子 {op}（要求严格定义域，如 log x>0 / sqrt x>=0）；"
                "跨它融合可能重排定义域守卫与求导顺序，按安全策略保持独立")
    if op == "power_spectrum":
        return ("二元逐元素功率谱（Re^2+Im^2）且紧邻对数定义域边界；"
                "保留独立节点以维持功率非负语义与对数守卫")
    if op in ("elem_add", "elem_sub", "elem_mul"):
        return "二元逐元素算子含两个动态输入，不在一元静态参数链融合范围内"
    if spec is not None and spec.elementwise:
        return "逐元素算子但未形成长度>=2 的相邻一元链（单节点或链被非融合算子隔断）"
    return f"非逐元素/跨元素算子 {op}（卷积/矩阵映射/归约/几何或 RIR 合成），不满足逐元素融合条件"


def plan_safe_fusion(graph: dict) -> dict:
    """Compute the conservative fusion plan and the fused graph."""
    nodes = graph["nodes"]
    by_id = {n["id"]: n for n in nodes}

    consumers: dict[str, list[str]] = {n["id"]: [] for n in nodes}
    for n in nodes:
        for ref in n.get("inputs", []):
            if ref in by_id:
                consumers[ref].append(n["id"])

    def eligible(nid: str) -> bool:
        node = by_id[nid]
        spec = OPS.get(node["op"])
        return (spec is not None and spec.fusible_unary
                and not spec.domain_sensitive
                and len(node.get("inputs", [])) == 1)

    # Chain successor for an eligible node: unique eligible consumer whose
    # sole input is this node.
    successor: dict[str, str | None] = {}
    for nid in by_id:
        if not eligible(nid):
            successor[nid] = None
            continue
        chain_children = [c for c in consumers[nid]
                         if eligible(c) and len(by_id[c].get("inputs", [])) == 1
                         and by_id[c]["inputs"][0] == nid]
        successor[nid] = chain_children[0] if len(chain_children) == 1 else None

    runs: list[list[str]] = []
    for nid in by_id:
        if not eligible(nid):
            continue
        predecessor = by_id[nid].get("inputs", [None])[0]
        starts_chain = predecessor is None or not eligible(predecessor)
        if not starts_chain:
            continue
        run = [nid]
        cur = nid
        while successor[cur] is not None:
            cur = successor[cur]
            run.append(cur)
        if len(run) >= 2:
            runs.append(run)

    products = []
    covered_set: set[str] = set()
    mapping = []
    rewire_terminal: dict[str, str] = {}

    for index, run in enumerate(runs, start=1):
        fusion_id = f"{FUSION_ID_PREFIX}{index}"
        fused_id = f"f_{fusion_id.lower()}_chain"
        first = by_id[run[0]]
        terminal = by_id[run[-1]]
        input_id = first["inputs"][0]
        steps = [{"op": by_id[nid]["op"],
                  "params": copy.deepcopy(by_id[nid].get("params", {}))}
                 for nid in run]
        expression = _expression_for_steps(steps)
        product = {
            "fusion_id": fusion_id,
            "fused_node_id": fused_id,
            "rule": "maximal_unary_elementwise_chain",
            "covered_original_nodes": list(run),
            "input_node": input_id,
            "terminal_original_node": run[-1],
            "output_shape": list(terminal["shape"]),
            "axes": terminal.get("axes", []),
            "expression": expression,
            "steps": steps,
            "policy": "preserve_primitive_order_and_domain_guards",
        }
        products.append(product)
        covered_set.update(run)
        rewire_terminal[run[-1]] = fused_id
        for nid in run:
            mapping.append({
                "original_node_id": nid,
                "original_op": by_id[nid]["op"],
                "decision": "covered_by_fusion",
                "fusion_id": fusion_id,
                "fused_node_id": fused_id,
                "role": "chain_member" if nid != run[-1] else "chain_terminal",
            })

    # Mapping entries for every node not covered.
    kept = []
    for n in nodes:
        nid = n["id"]
        if nid in covered_set:
            continue
        reason = _keep_reason(n)
        kept.append({"node_id": nid, "op": n["op"], "decision": "kept_unfused",
                     "reason": reason})
        mapping.append({
            "original_node_id": nid,
            "original_op": n["op"],
            "decision": "unchanged",
            "fusion_id": None,
            "fused_node_id": nid,
            "role": "outside_fusion",
            "reason": reason,
        })

    fused_graph = _build_fused_graph(graph, products, rewire_terminal)

    plan = {
        "schema": "fusion-plan/v1",
        "fusion_policy": "conservative_elementwise_chain; domain-sensitive and "
                         "non-elementwise operators kept independent",
        "products": products,
        "mapping": sorted(mapping, key=lambda m: m["original_node_id"]),
        "kept_unfused": sorted(kept, key=lambda k: k["node_id"]),
        "covered_node_count": len(covered_set),
        "fused_graph": fused_graph,
        "fused_graph_path_hint": "fused_graph.json",
    }
    return plan


def _build_fused_graph(graph: dict, products: list[dict],
                       rewire_terminal: dict[str, str]) -> dict:
    fused = copy.deepcopy(graph)
    covered = {nid for p in products for nid in p["covered_original_nodes"]}
    new_nodes = [n for n in fused["nodes"] if n["id"] not in covered]

    for product in products:
        terminal = next(n for n in graph["nodes"]
                         if n["id"] == product["terminal_original_node"])
        fused_node = {
            "id": product["fused_node_id"],
            "op": "fused_chain",
            "inputs": [product["input_node"]],
            "shape": list(product["output_shape"]),
            "axes": product.get("axes", []),
            "params": {"steps": product["steps"],
                       "expression": product["expression"],
                       "fusion_id": product["fusion_id"],
                       "covered_original_nodes":
                           product["covered_original_nodes"]},
            "tags": ["fusion_product", product["fusion_id"]],
        }
        new_nodes.append(fused_node)

    for node in new_nodes:
        node["inputs"] = [rewire_terminal.get(ref, ref)
                          for ref in node.get("inputs", [])]
    fused["nodes"] = new_nodes
    fused["outputs"] = [rewire_terminal.get(out, out)
                        for out in graph.get("outputs", [])]
    fused["fusion_transform"] = {
        "kind": "conservative_safe_fusion",
        "products": [{"fusion_id": p["fusion_id"],
                      "fused_node_id": p["fused_node_id"],
                      "covered_original_nodes": p["covered_original_nodes"]}
                     for p in products],
    }
    return fused


def candidate_merge_plan(original_graph: dict, candidate_graph: dict) -> dict:
    """Build a comparison plan for an external (designer-style) merged graph."""
    products = []
    mapping = []
    for node in candidate_graph["nodes"]:
        if node["op"] not in ("fused_naive_logpower", "fused_chain"):
            continue
        params = node.get("params", {})
        covered = params.get("covered_original_nodes", [])
        if not covered:
            continue
        product = {
            "fusion_id": "F-CANDIDATE",
            "fused_node_id": node["id"],
            "rule": params.get("rewrite", node["op"]),
            "covered_original_nodes": list(covered),
            "input_node": node["inputs"][0] if node.get("inputs") else None,
            "terminal_original_node": covered[-1],
            "output_shape": list(node["shape"]),
            "axes": node.get("axes", []),
            "expression": params.get("rewrite", node["op"]),
            "steps": [],
            "policy": "external_designer_merge_candidate",
        }
        products.append(product)
        for nid in covered:
            mapping.append({"original_node_id": nid,
                            "original_op": _op_of(original_graph, nid),
                            "decision": "covered_by_candidate_merge",
                            "fusion_id": product["fusion_id"],
                            "fused_node_id": node["id"],
                            "role": "candidate_chain_member"})
    for n in original_graph["nodes"]:
        if any(n["id"] in p["covered_original_nodes"] for p in products):
            continue
        mapping.append({"original_node_id": n["id"], "original_op": n["op"],
                        "decision": "unchanged", "fusion_id": None,
                        "fused_node_id": n["id"], "role": "outside_fusion"})
    return {"schema": "fusion-plan/v1",
            "fusion_policy": "external candidate merge",
            "products": products, "mapping": mapping,
            "kept_unfused": [], "covered_node_count":
            sum(len(p["covered_original_nodes"]) for p in products),
            "fused_graph": candidate_graph}


def _op_of(graph: dict, node_id: str) -> str:
    for n in graph["nodes"]:
        if n["id"] == node_id:
            return n["op"]
    return "unknown"
