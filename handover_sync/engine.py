"""交接事件同步引擎：批次校验、去重、部分聚合、扣减账目与全局合并。

去重键 = (终端标识, 事件序号)。同一去重键首次到达时进入部分聚合；
再次到达时生成扣减账目，判定依据分为：
- 整批重传：本批次声明范围已被同终端更早批次的声明范围并集完全覆盖；
- 部分重发：其余重复情形（范围部分重叠或同批次内重发）。
同一去重键出现不同交接数量时标记为序号冲突，保留首见值并记入核对报告。
"""
from collections import defaultdict
from dataclasses import dataclass, field

REASON_FULL_BATCH = "整批重传"
REASON_PARTIAL = "部分重发"

ERR_MISSING_FIELD = "E_MISSING_FIELD"
ERR_DUPLICATE_BATCH = "E_DUPLICATE_BATCH"
ERR_INVERTED_RANGE = "E_INVERTED_RANGE"

EVENT_FIELDS = ("terminal_id", "event_seq", "site", "material",
                "quantity", "local_time", "batch_id")
DECL_FIELDS = ("batch_id", "terminal_id", "seq_start", "seq_end")


def event_key(event):
    return (event["terminal_id"], event["event_seq"])


def validate_declarations(decls):
    """校验批次声明，返回 (受理列表, 拒绝明细列表)。"""
    accepted, rejected = [], []
    seen_ids = set()
    for raw in decls:
        bid = raw.get("batch_id")
        missing = [f for f in DECL_FIELDS if f not in raw or raw[f] is None]
        if missing:
            rejected.append({"batch_id": bid, "error_code": ERR_MISSING_FIELD,
                             "detail": "批次声明缺字段: " + ",".join(missing)})
            if bid is not None:
                seen_ids.add(bid)
            continue
        if bid in seen_ids:
            rejected.append({"batch_id": bid, "error_code": ERR_DUPLICATE_BATCH,
                             "detail": "重复的批次声明"})
            continue
        seen_ids.add(bid)
        if raw["seq_start"] > raw["seq_end"]:
            rejected.append({"batch_id": bid, "error_code": ERR_INVERTED_RANGE,
                             "detail": f"序号范围整体倒置: [{raw['seq_start']}, {raw['seq_end']}]"})
            continue
        accepted.append(dict(raw))
    return accepted, rejected


def validate_events(events):
    """校验事件字段完整性，返回 (有效事件, 缺字段事件明细)。"""
    valid, malformed = [], []
    for raw in events:
        missing = [f for f in EVENT_FIELDS if f not in raw or raw[f] is None]
        if missing:
            malformed.append({
                "event": {k: raw.get(k) for k in ("terminal_id", "event_seq", "batch_id")},
                "error_code": ERR_MISSING_FIELD,
                "detail": "事件缺字段: " + ",".join(missing),
            })
        else:
            valid.append(raw)
    return valid, malformed


def merge_intervals(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def range_covered(start, end, merged_intervals):
    return any(s <= start and end <= e for s, e in merged_intervals)


def process_batch(decl, events, seen, full_cover):
    """处理单个批次，返回 (部分聚合, 首见键, 扣减账目, 未声明事件, 序号冲突)。

    seen: {去重键: (首见批次号, 首见数量)}，原地更新。
    """
    bid = decl["batch_id"]
    cells = defaultdict(lambda: [0, 0])
    keys, deductions, undeclared, conflicts = {}, [], [], []
    for e in sorted(events, key=lambda x: x["event_seq"]):
        if not (decl["seq_start"] <= e["event_seq"] <= decl["seq_end"]):
            undeclared.append(e)
            continue
        key = event_key(e)
        if key in seen:
            first_bid, first_qty = seen[key]
            conflict = first_qty != e["quantity"]
            if conflict:
                conflicts.append({
                    "terminal_id": key[0], "event_seq": key[1],
                    "first_batch_id": first_bid, "first_quantity": first_qty,
                    "conflict_batch_id": bid, "conflict_quantity": e["quantity"],
                })
            deductions.append({
                "batch_id": bid, "terminal_id": key[0], "event_seq": key[1],
                "site": e["site"], "material": e["material"],
                "quantity": e["quantity"],
                "reason": REASON_FULL_BATCH if full_cover else REASON_PARTIAL,
                "conflict": conflict, "first_batch_id": first_bid,
            })
        else:
            seen[key] = (bid, e["quantity"])
            keys[key] = e["quantity"]
            cell = cells[(e["site"], e["material"])]
            cell[0] += e["quantity"]
            cell[1] += 1
    return dict(cells), keys, deductions, undeclared, conflicts


@dataclass
class SyncResult:
    kind: str
    accepted: list
    rejected: list
    malformed_events: list
    partials: dict          # 批次号 -> {(站点, 物资编码): [数量和, 事件计数]}
    batch_keys: dict        # 批次号 -> {去重键: 数量}（首见键，用于合并防重与证据定位）
    deductions: list
    undeclared: list
    conflicts: list
    ignored_events: int     # 属于被拒绝/未声明批次的事件数
    global_agg: dict        # (站点, 物资编码) -> 交接数量
    global_counts: dict     # (站点, 物资编码) -> 事件计数
    affected_batches: list = field(default_factory=list)


def merge_partials(partials, batch_keys=None):
    """合并各批次部分聚合为全局 (站点, 物资编码) 聚合。

    提供 batch_keys 时校验同一去重键不跨批次重复进入求和。
    """
    if batch_keys is not None:
        owner = {}
        for bid in sorted(batch_keys):
            for key in batch_keys[bid]:
                if key in owner:
                    raise ValueError(
                        f"去重键 {key} 跨批次重复进入合并: 批次 {owner[key]} 与 {bid}")
                owner[key] = bid
    agg, counts = defaultdict(int), defaultdict(int)
    for bid in sorted(partials):
        for group, (qty, cnt) in partials[bid].items():
            agg[group] += qty
            counts[group] += cnt
    return dict(agg), dict(counts)


def full_sync(events, decls, kind="full"):
    """全量同步：按批次号升序处理，最小批次号为首见批次。"""
    accepted, rejected = validate_declarations(decls)
    valid, malformed = validate_events(events)
    accepted_ids = {d["batch_id"] for d in accepted}
    by_batch = defaultdict(list)
    ignored = 0
    for e in valid:
        if e["batch_id"] in accepted_ids:
            by_batch[e["batch_id"]].append(e)
        else:
            ignored += 1
    seen = {}
    ranges_by_terminal = defaultdict(list)
    partials, batch_keys, deductions, undeclared, conflicts = {}, {}, [], [], []
    for decl in sorted(accepted, key=lambda d: d["batch_id"]):
        bid = decl["batch_id"]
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
    global_agg, global_counts = merge_partials(partials, batch_keys)
    return SyncResult(kind, accepted, rejected, malformed, partials, batch_keys,
                      deductions, undeclared, conflicts, ignored,
                      global_agg, global_counts)


def compare_groups(left, right):
    """逐 (站点, 物资编码) 比对两组聚合，返回差异列表（为空表示一致）。"""
    diffs = []
    for group in sorted(set(left) | set(right)):
        a, b = left.get(group, 0), right.get(group, 0)
        if a != b:
            diffs.append({"site": group[0], "material": group[1],
                          "left": a, "right": b})
    return diffs


def group_evidence(result, site, material):
    """定位某 (站点, 物资编码) 分组涉及的批次与去重键依据。"""
    first_seen = []
    for bid in sorted(result.batch_keys):
        for key in result.batch_keys[bid]:
            first_seen.append({"batch_id": bid, "terminal_id": key[0],
                               "event_seq": key[1]})
    deds = [{"batch_id": r["batch_id"], "terminal_id": r["terminal_id"],
             "event_seq": r["event_seq"], "quantity": r["quantity"],
             "reason": r["reason"]}
            for r in result.deductions
            if r["site"] == site and r["material"] == material]
    return {"site": site, "material": material,
            "deductions": deds, "first_seen_key_count": len(first_seen)}


def deduction_invariant(result, events):
    """逐批次核对恒等式：范围内到达数量 = 部分聚合数量 + 扣减数量。

    返回不满足恒等式的批次号列表（为空表示全部成立）。
    """
    valid, _ = validate_events(events)
    decl = {d["batch_id"]: d for d in result.accepted}
    in_range = defaultdict(int)
    for e in valid:
        d = decl.get(e["batch_id"])
        if d and d["seq_start"] <= e["event_seq"] <= d["seq_end"]:
            in_range[e["batch_id"]] += e["quantity"]
    deducted = defaultdict(int)
    for r in result.deductions:
        deducted[r["batch_id"]] += r["quantity"]
    partial_sum = {bid: sum(cell[0] for cell in cells.values())
                   for bid, cells in result.partials.items()}
    bad = []
    for bid in sorted(set(in_range) | set(deducted) | set(partial_sum)):
        if in_range.get(bid, 0) != partial_sum.get(bid, 0) + deducted.get(bid, 0):
            bad.append(bid)
    return bad
