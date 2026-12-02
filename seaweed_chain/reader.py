"""Read-path planning and execution with an explicit layer/block cost model.

Two modes share one hop schema:
- ``baseline``: original unmerged chain (one sparse segment layer per snapshot
  plus the HEAD layer), full newest->oldest descent.  This is the independent
  layer-by-layer oracle path required by the acceptance.
- ``pruned``: compacted chain (HEAD + merged nodes).  Merged-away snapshot
  versions are routed through ``redirect_map`` to the retained original block
  recorded by the merge ownership table.

Cost accounting (applied identically in both modes):
- every inspected chain layer/node counts one ``layers_visited``;
- every data-block record actually loaded to evaluate or return a value counts
  one ``blocks_accessed`` (including candidate blocks rejected by the target
  time boundary during a historical descent).
"""

from __future__ import annotations
from typing import Any

from .errors import E_BLOCK_MISSING, BusinessError


class BlockStore:
    """Read-only view over block records; reclaimed/missing blocks raise."""

    def __init__(self, blocks: dict[str, dict[str, Any]]):
        self.blocks = blocks

    def get(self, block_id: str) -> dict[str, Any]:
        block = self.blocks.get(block_id)
        if block is None:
            raise BusinessError(
                E_BLOCK_MISSING,
                f"数据块 {block_id} 在当前合并视图中不存在（可能已被误回收）",
                {"block_id": block_id},
            )
        if block.get("status") == "reclaimed":
            raise BusinessError(
                E_BLOCK_MISSING,
                f"数据块 {block_id} 已被标记回收",
                {"block_id": block_id, "status": "reclaimed"},
            )
        return block


def build_requests(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """One latest request per channel plus one request per live snapshot view."""
    requests: list[dict[str, Any]] = []
    for key in analysis["all_keys"]:
        requests.append(
            {"request_id": f"REQ-{key}-LATEST", "key": key, "target": "latest"}
        )
    for version in analysis["live_versions"]:
        for key in analysis["all_keys"]:
            if key in analysis["snapshot_refs"][version]:
                requests.append(
                    {
                        "request_id": f"REQ-{key}-V{version}",
                        "key": key,
                        "target": version,
                    }
                )
    return requests


def oracle_value(analysis: dict[str, Any], request: dict[str, Any]) -> int | None:
    """Independent value from the interval/reference analysis tables."""
    key = request["key"]
    target = request["target"]
    if target == "latest":
        return analysis["blocks"][analysis["latest_bid"][key]]["value"]
    bid = analysis["snapshot_refs"][int(target)].get(key)
    return analysis["blocks"][bid]["value"] if bid else None


def _hop(step: int, node: dict[str, Any], entry: dict[str, Any] | None,
         decision: str, basis: str) -> dict[str, Any]:
    return {
        "step": step,
        "node_id": node["node_id"],
        "node_kind": node["kind"],
        "node_version": node.get("version"),
        "segment_lo": node["lo"],
        "segment_hi": node["hi"],
        "entry_block_id": entry["block_id"] if entry else None,
        "entry_seq": entry["seq"] if entry else None,
        "decision": decision,
        "basis": basis,
    }


def execute_request(
    request: dict[str, Any],
    nodes: list[dict[str, Any]],
    store: BlockStore,
    cutoff_map: dict[int, int] | None = None,
    redirect_map: dict[tuple[int, str], str] | None = None,
    mode: str = "baseline",
) -> dict[str, Any]:
    """Plan and execute one read; returns the full path run with costs."""
    key = request["key"]
    target = request["target"]
    ordered = sorted(nodes, key=lambda node: node["hi"], reverse=True)
    hops: list[dict[str, Any]] = []
    layers_visited = 0
    blocks_accessed = 0
    resolved_block_id: str | None = None
    value: int | None = None
    redirect_used = False
    status = "resolved"
    error_code: str | None = None
    error_message: str | None = None

    def record_hop(node, entry, decision, basis, load_block: bool):
        nonlocal layers_visited, blocks_accessed, resolved_block_id, value
        layers_visited += 1
        hop = _hop(len(hops) + 1, node, entry, decision, basis)
        loaded = None
        if load_block and entry is not None:
            loaded = store.get(entry["block_id"])
            blocks_accessed += 1
        hops.append(hop)
        return loaded

    try:
        if target == "latest":
            for node in ordered:
                entry = node["entries"].get(key)
                if entry is None:
                    record_hop(
                        node, None, "fallback_miss",
                        f"最新层序 {node['node_id']} 段 ({node['lo']}, {node['hi']}] "
                        f"无键 {key} 的层内条目，回退到下一层继续回溯。",
                        load_block=False,
                    )
                    continue
                block = record_hop(
                    node, entry, "hit_latest",
                    f"{node['node_id']} 命中 {key} 条目 {entry['block_id']} "
                    f"(seq={entry['seq']}, value={entry['value']})；"
                    "按段序该层是最新含键层，其块即最新读数，停止回溯。",
                    load_block=True,
                )
                resolved_block_id = block["block_id"]
                value = block["value"]
                break
            if resolved_block_id is None:
                status = "unresolved"
        else:
            version = int(target)
            cutoff = (cutoff_map or {})[version]
            redirected_bid = (redirect_map or {}).get((version, key)) if mode == "pruned" else None

            if redirected_bid is not None:
                home = next(node for node in ordered if node["lo"] < cutoff <= node["hi"])
                home_index = ordered.index(home)
                for node in ordered[:home_index]:
                    entry = node["entries"].get(key)
                    record_hop(
                        node, entry, "jump_newer_group",
                        f"裁剪跳跃：{node['node_id']} 段 ({node['lo']}, {node['hi']}] "
                        f"整体晚于目标快照 v{version} 的 cutoff={cutoff}，"
                        "按段元数据直接跳过，不读取候选块。",
                        load_block=False,
                    )
                block = store.get(redirected_bid)
                blocks_accessed += 1
                layers_visited += 1
                redirect_used = True
                hops.append(
                    _hop(
                        len(hops) + 1, home, home["entries"].get(key), "redirect_hit",
                        f"目标版本 v{version} 的原始层已并入 {home['node_id']}；"
                        f"经合并归属/版本重定向 v{version}.{key} -> 保留块 {redirected_bid}"
                        f"（块值={block['value']}），直接读取保留块。",
                    )
                )
                resolved_block_id = block["block_id"]
                value = block["value"]
            else:
                for node in ordered:
                    entry = node["entries"].get(key)
                    if node["hi"] > cutoff:
                        if entry is None:
                            record_hop(
                                node, None, "jump_newer_miss",
                                f"{node['node_id']} 上界 {node['hi']} 晚于目标 cutoff {cutoff} "
                                f"且无 {key} 条目，跳过该更新层。",
                                load_block=False,
                            )
                            continue
                        block = record_hop(
                            node, entry, "reject_too_new",
                            f"{node['node_id']} 含 {key} 候选块 {entry['block_id']} "
                            f"(seq={entry['seq']})，但其逻辑序号晚于目标 cutoff {cutoff}，"
                            "不属于目标快照断面，判定为过新并回退下一层。",
                            load_block=True,
                        )
                        if block["seq"] <= cutoff:  # invariant guard
                            resolved_block_id = block["block_id"]
                            value = block["value"]
                            hops[-1]["decision"] = "hit"
                            break
                        continue
                    if entry is None:
                        record_hop(
                            node, None, "fallback_miss",
                            f"{node['node_id']} 段 ({node['lo']}, {node['hi']}] "
                            f"（<= cutoff {cutoff}）无 {key} 条目，回退到更旧层。",
                            load_block=False,
                        )
                        continue
                    block = record_hop(
                        node, entry, "hit",
                        f"{node['node_id']} 命中目标断面块 {entry['block_id']} "
                        f"(seq={entry['seq']} <= cutoff {cutoff}, value={entry['value']})，"
                        "该块即目标快照版本下的有效值，停止回溯。",
                        load_block=True,
                    )
                    resolved_block_id = block["block_id"]
                    value = block["value"]
                    break
                if resolved_block_id is None:
                    status = "unresolved"
    except BusinessError as exc:
        status = "error"
        error_code = exc.code
        error_message = exc.message
        if exc.details.get("block_id") and resolved_block_id is None:
            resolved_block_id = exc.details["block_id"]

    return {
        "request_id": request["request_id"],
        "key": key,
        "target": target,
        "target_label": "latest" if target == "latest" else f"v{target}",
        "mode": mode,
        "status": status,
        "value": value,
        "resolved_block_id": resolved_block_id,
        "redirect_used": redirect_used,
        "layers_visited": layers_visited,
        "blocks_accessed": blocks_accessed,
        "hops": hops,
        "error_code": error_code,
        "error_message": error_message,
    }
