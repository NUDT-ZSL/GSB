"""增量同步：仅对新增批次与声明范围发生变化的批次重建部分聚合与扣减账目。

受影响批次集合 = 新增批次 并 声明范围变化批次，再按首见键依赖做精确扩散：
- 受影响批次的新声明不再覆盖某首见键时，持有该键的后续批次可能晋升为首见；
- 受影响批次新覆盖某键且批次号小于旧首见批次时，旧首见批次被抢占。
未受影响批次直接复用 SQLite 中的快照与首见键索引，最后与全量重算逐组比对。
"""
from collections import defaultdict

from engine import (merge_intervals, merge_partials, process_batch,
                    range_covered, validate_declarations, validate_events)


def merge_declarations(old_decls, new_decls):
    """合并声明：新声明按批次号替换旧声明（范围变更语义），其余保留。"""
    replaced = {d["batch_id"] for d in new_decls if d.get("batch_id") is not None}
    kept = [d for d in old_decls if d.get("batch_id") not in replaced]
    return kept + list(new_decls)


def plan_affected(old_decls, new_decls):
    """识别新增批次与声明范围变化的批次。"""
    old_map = {d["batch_id"]: d for d in old_decls if d.get("batch_id") is not None}
    added, changed = set(), set()
    for raw in new_decls:
        bid = raw.get("batch_id")
        if bid is None:
            continue
        old = old_map.get(bid)
        if old is None:
            added.add(bid)
            continue
        old_sig = (old.get("terminal_id"), old.get("seq_start"), old.get("seq_end"))
        new_sig = (raw.get("terminal_id"), raw.get("seq_start"), raw.get("seq_end"))
        if old_sig != new_sig:
            changed.add(bid)
    return added, changed


def _covers(decl, key):
    if decl is None or decl.get("terminal_id") != key[0]:
        return False
    if decl.get("seq_start") is None or decl.get("seq_end") is None:
        return False
    return decl["seq_start"] <= key[1] <= decl["seq_end"]


def expand_affected(base_affected, old_decl_map, new_decl_map, occur, first):
    """按首见键依赖把受影响集合扩散到不动点。"""
    affected = set(base_affected)
    while True:
        grown = set(affected)
        for key, holders in occur.items():
            hit = holders & affected
            if not hit:
                continue
            old_first = first.get(key)
            if old_first in hit and not _covers(new_decl_map.get(old_first), key):
                grown |= holders
            if old_first is not None and old_first not in hit:
                for bid in hit:
                    newly_covers = (_covers(new_decl_map.get(bid), key)
                                    and not _covers(old_decl_map.get(bid), key))
                    if bid < old_first and newly_covers:
                        grown.add(old_first)
        if grown == affected:
            return affected
        affected = grown


def incremental_sync(all_events, merged_decls, affected, stored_keys,
                     stored_snapshots):
    """重建受影响批次，复用未受影响批次的存储状态，返回增量结果。

    stored_keys:      {去重键: (首见批次号, 数量)}，来自 key_index；
    stored_snapshots: {批次号: {(站点, 物资编码): [数量和, 计数]}}，最新快照。
    """
    accepted, rejected = validate_declarations(merged_decls)
    valid, malformed = validate_events(all_events)
    accepted_ids = {d["batch_id"] for d in accepted}
    affected &= accepted_ids
    by_batch = defaultdict(list)
    for e in valid:
        if e["batch_id"] in accepted_ids:
            by_batch[e["batch_id"]].append(e)
    seen = {k: v for k, v in stored_keys.items() if v[0] not in affected}
    ranges_by_terminal = defaultdict(list)
    partials, batch_keys, deductions, undeclared, conflicts = {}, {}, [], [], []
    for decl in sorted(accepted, key=lambda d: d["batch_id"]):
        bid = decl["batch_id"]
        if bid in affected:
            prior = merge_intervals(ranges_by_terminal[decl["terminal_id"]])
            full_cover = range_covered(decl["seq_start"], decl["seq_end"], prior)
            cells, keys, deds, unds, confs = process_batch(
                decl, by_batch.get(bid, []), seen, full_cover)
            partials[bid] = cells
            batch_keys[bid] = keys
            deductions += deds
            undeclared += unds
            conflicts += confs
        ranges_by_terminal[decl["terminal_id"]].append(
            (decl["seq_start"], decl["seq_end"]))
    merged_partials = {bid: cells for bid, cells in stored_snapshots.items()
                       if bid not in affected and bid in accepted_ids}
    merged_partials.update(partials)
    merged_keys = defaultdict(dict)
    for key, (bid, qty) in stored_keys.items():
        if bid not in affected and bid in accepted_ids:
            merged_keys[bid][key] = qty
    for bid, keys in batch_keys.items():
        merged_keys[bid] = keys
    global_agg, global_counts = merge_partials(merged_partials, dict(merged_keys))
    return {
        "accepted": accepted,
        "rejected": rejected,
        "malformed_events": malformed,
        "affected_batches": sorted(affected),
        "partials": partials,
        "batch_keys": batch_keys,
        "deductions": deductions,
        "undeclared": undeclared,
        "conflicts": conflicts,
        "global_agg": global_agg,
        "global_counts": global_counts,
    }
