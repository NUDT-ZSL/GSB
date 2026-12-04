"""裁剪谓词生成与逐分区裁剪判定。

- `build_predicate_expr` 把归一后的省份等值条件与月份等值/区间条件拼成可读的
  SQL 谓词表达式；归一失败或省份未知时显式生成 `1 = 1`（恒真）回退谓词。
- `decide_partitions` 对分区描述表中的每个分区逐项求值，输出命中清单、每个命中
  分区的扫描行数，以及每个未命中分区被裁剪的具体判定依据。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

from .normalize import NormalizedQuery

PRED_FALLBACK = "fallback_constant_true"
PRED_NO_KEY = "no_key_conditions"


@dataclass
class PartitionDecision:
    partition_id: str
    table_name: str
    province_code: str
    stat_month: int
    hit: bool
    province_ok: bool
    month_ok: bool
    scan_rows: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_predicate_expr(norm: NormalizedQuery) -> tuple[str, str]:
    """返回 (谓词表达式, 谓词类型)。表达式仅用于账目展示与核验留痕。"""
    if norm.needs_fallback:
        return "1 = 1", PRED_FALLBACK

    clauses: list[str] = []
    has_province = norm.province_code is not None
    month_mode = norm.month.mode

    if has_province:
        clauses.append(f"province_code = '{norm.province_code}'")
    if month_mode == "eq" and norm.month.ym is not None:
        clauses.append(f"stat_month = {norm.month.ym}")
    elif month_mode == "range" and norm.month.lo is not None and norm.month.hi is not None:
        clauses.append(f"stat_month BETWEEN {norm.month.lo} AND {norm.month.hi}")

    if not clauses:
        return "1 = 1", PRED_NO_KEY

    if has_province and month_mode == "eq":
        kind = "province_eq_month_eq"
    elif has_province and month_mode == "range":
        kind = "province_eq_month_range"
    elif has_province:
        kind = "province_eq_only"
    elif month_mode == "eq":
        kind = "month_eq_only"
    else:
        kind = "month_range_only"
    return " AND ".join(clauses), kind


def _province_basis(reg_code: str, norm: NormalizedQuery) -> tuple[bool, str]:
    if norm.province_code is None:
        return True, "省份条件缺省，省份维不限制"
    if reg_code == norm.province_code:
        return True, f"省份等值命中：分区 province_code={reg_code} = 归一编码 {norm.province_code}"
    return False, (
        f"省份等值不满足：分区 province_code={reg_code} ≠ 归一省份编码 {norm.province_code}"
    )


def _month_basis(stat_month: int, norm: NormalizedQuery) -> tuple[bool, str]:
    month = norm.month
    if month.mode == "eq" and month.ym is not None:
        if stat_month == month.ym:
            return True, f"月份等值命中：分区 stat_month={stat_month} = 归一年月 {month.ym}"
        return False, f"月份等值不满足：分区 stat_month={stat_month} ≠ 目标年月 {month.ym}"
    if month.mode == "range" and month.lo is not None and month.hi is not None:
        if month.lo <= stat_month <= month.hi:
            return True, (
                f"月份区间命中：分区 stat_month={stat_month} ∈ [{month.lo}, {month.hi}]"
            )
        if stat_month < month.lo:
            return False, (
                f"月份区间裁剪：分区 stat_month={stat_month} 早于区间起点 {month.lo} "
                f"（要求 BETWEEN {month.lo} AND {month.hi}）"
            )
        return False, (
            f"月份区间裁剪：分区 stat_month={stat_month} 晚于区间终点 {month.hi} "
            f"（要求 BETWEEN {month.lo} AND {month.hi}）"
        )
    return True, "月份条件缺省或已安全回退，月份维不参与键裁剪"


def decide_partitions(
    registry: list[dict[str, Any]], norm: NormalizedQuery
) -> list[PartitionDecision]:
    """对分区描述表逐分区求值裁剪谓词，未命中也给出判定依据。"""
    decisions: list[PartitionDecision] = []
    fallback = norm.needs_fallback
    fallback_note = ""
    if fallback:
        codes = sorted({step.code for step in norm.steps if step.code})
        fallback_note = (
            f"安全回退全分区扫描（业务码 {','.join(codes) or 'UNKNOWN'}；"
            f"原因：{'；'.join(norm.fallback_reasons)}），裁剪谓词退化为 1=1"
        )

    for reg in registry:
        province_ok, province_basis = _province_basis(reg["level1_province_code"], norm)
        month_ok, month_basis = _month_basis(int(reg["level2_stat_month"]), norm)
        structural_hit = province_ok and month_ok
        hit = True if fallback else structural_hit

        if fallback:
            reason = f"{fallback_note}；本分区纳入扫描。键判定：{province_basis}；{month_basis}"
        elif hit:
            reason = f"命中分区：{province_basis}；{month_basis}"
        else:
            failed = []
            if not province_ok:
                failed.append(province_basis)
            if not month_ok:
                failed.append(month_basis)
            reason = "被裁剪，不扫描本分区 —— " + "；".join(failed)

        decisions.append(
            PartitionDecision(
                partition_id=reg["partition_id"],
                table_name=reg["table_name"],
                province_code=reg["level1_province_code"],
                stat_month=int(reg["level2_stat_month"]),
                hit=hit,
                province_ok=province_ok,
                month_ok=month_ok,
                scan_rows=int(reg["row_count"]) if hit else 0,
                reason=reason,
            )
        )
    return decisions


def hit_partition_records(decisions: list[PartitionDecision]) -> list[dict[str, Any]]:
    return [
        {
            "partition_id": d.partition_id,
            "table_name": d.table_name,
            "province_code": d.province_code,
            "stat_month": d.stat_month,
            "scan_rows": d.scan_rows,
        }
        for d in decisions
        if d.hit
    ]


def total_scan_rows(decisions: list[PartitionDecision]) -> int:
    return sum(d.scan_rows for d in decisions if d.hit)
