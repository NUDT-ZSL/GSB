"""业务要求3: 用估计偏移校正 span 时间戳, 并按可追溯规则修复因果不变量.

不变量:
  I1 同一 span 结束不早于开始 (end >= start)
  I2 父 span 覆盖子 span (parent.start <= child.start, child.end <= parent.end)
每次修复都追加 repair 记录 (规则名 + 前后值), 不静默丢弃.
"""

RULE_INVERTED_INTERVAL = "INVERTED_INTERVAL"        # 校正/原始区间倒置, 结束提前到开始
RULE_CHILD_BEFORE_PARENT = "CHILD_BEFORE_PARENT_START"  # 子开始早于父开始, 钳到父开始
RULE_CHILD_AFTER_PARENT = "CHILD_AFTER_PARENT_END"      # 子结束晚于父结束, 钳到父结束


def apply_offsets(spans, offsets):
    """按服务偏移校正时间戳: corrected = observed - offset[service]."""
    corrected = []
    for span in spans:
        offset = offsets.get(span["service"], 0.0)
        fixed = dict(span)
        fixed["start_ms"] = span["start_ms"] - offset
        fixed["end_ms"] = span["end_ms"] - offset
        fixed["clock_offset_ms"] = offset
        corrected.append(fixed)
    return corrected


def repair_trace(spans):
    """对单条 trace 的已校正 span 强制满足 I1/I2, 返回 repairs 列表.

    处理顺序: 先修自身倒置 (I1), 再自顶向下钳到父区间 (I2).
    """
    repairs = []
    by_id = {s["span_id"]: s for s in spans}

    for span in spans:
        if span["end_ms"] < span["start_ms"]:
            repairs.append(
                {
                    "rule": RULE_INVERTED_INTERVAL,
                    "span_id": span["span_id"],
                    "before": {"start_ms": span["start_ms"], "end_ms": span["end_ms"]},
                    "after": {"start_ms": span["start_ms"], "end_ms": span["start_ms"]},
                    "reason": "校正后结束早于开始, 结束时间对齐到开始时间",
                }
            )
            span["end_ms"] = span["start_ms"]

    # 自顶向下: 先保证父已修完再修子, 按父链深度排序
    def depth(span):
        d = 0
        node = span
        seen = set()
        while node.get("parent_id") in by_id and node["span_id"] not in seen:
            seen.add(node["span_id"])
            node = by_id[node["parent_id"]]
            d += 1
        return d

    for span in sorted(spans, key=depth):
        parent = by_id.get(span.get("parent_id") or "")
        if parent is None:
            continue
        if span["start_ms"] < parent["start_ms"]:
            repairs.append(
                {
                    "rule": RULE_CHILD_BEFORE_PARENT,
                    "span_id": span["span_id"],
                    "parent_id": parent["span_id"],
                    "before": {"start_ms": span["start_ms"]},
                    "after": {"start_ms": parent["start_ms"]},
                    "reason": "子 span 开始越出父 span 下界, 钳制到父开始时间",
                }
            )
            span["start_ms"] = parent["start_ms"]
        if span["end_ms"] > parent["end_ms"]:
            repairs.append(
                {
                    "rule": RULE_CHILD_AFTER_PARENT,
                    "span_id": span["span_id"],
                    "parent_id": parent["span_id"],
                    "before": {"end_ms": span["end_ms"]},
                    "after": {"end_ms": parent["end_ms"]},
                    "reason": "子 span 结束越出父 span 上界, 钳制到父结束时间",
                }
            )
            span["end_ms"] = parent["end_ms"]
        if span["end_ms"] < span["start_ms"]:
            repairs.append(
                {
                    "rule": RULE_INVERTED_INTERVAL,
                    "span_id": span["span_id"],
                    "before": {"start_ms": span["start_ms"], "end_ms": span["end_ms"]},
                    "after": {"start_ms": span["start_ms"], "end_ms": span["start_ms"]},
                    "reason": "父界钳制后区间倒置, 结束时间对齐到开始时间",
                }
            )
            span["end_ms"] = span["start_ms"]
    return repairs


def correct_trace(spans, offsets):
    """校正单条 trace 并修复不变量, 返回 (corrected_spans, repairs)."""
    corrected = apply_offsets(spans, offsets)
    repairs = repair_trace(corrected)
    return corrected, repairs
