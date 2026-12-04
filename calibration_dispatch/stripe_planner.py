"""条带（stripe）几何映射与区间合并。

块卷按固定条带宽度 ``stripe_width_blocks`` 切分；每个条带覆盖一段固定
波长范围。批次同时携带起始块/块数与波长区间，本模块把两者都映射成
条带下标区间并互相校验，然后把同一轮次内重叠或相邻的条带区间合并成
整条带读取计划。

仅使用 Python 标准库。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


SCHEMA_VERSION = "calibration-dispatch/v1"


@dataclass(frozen=True)
class Geometry:
    """块卷与波长-条带几何参数。"""

    stripe_width_blocks: int
    total_blocks: int
    wavelength_min_nm: float
    wavelength_max_nm: float

    @property
    def n_stripes(self) -> int:
        return (self.total_blocks + self.stripe_width_blocks - 1) // self.stripe_width_blocks

    @property
    def nm_per_block(self) -> float:
        return (self.wavelength_max_nm - self.wavelength_min_nm) / self.total_blocks

    def wavelength_edge_nm(self, block_boundary: int) -> float:
        """块边界 ``b``（第 b 个块的左边缘）对应的波长。"""
        return self.wavelength_min_nm + block_boundary * self.nm_per_block

    def stripe_wavelength_range(self, stripe_id: int) -> tuple[float, float]:
        lo_block = stripe_id * self.stripe_width_blocks
        hi_block = min(self.total_blocks, (stripe_id + 1) * self.stripe_width_blocks)
        return self.wavelength_edge_nm(lo_block), self.wavelength_edge_nm(hi_block)

    def block_to_stripe(self, block: int) -> int:
        return block // self.stripe_width_blocks

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "Geometry":
        return cls(
            stripe_width_blocks=int(config["stripe_width_blocks"]),
            total_blocks=int(config["total_blocks"]),
            wavelength_min_nm=float(config["wavelength_min_nm"]),
            wavelength_max_nm=float(config["wavelength_max_nm"]),
        )


def _close_float(value: float, digits: int = 6) -> float:
    """消除浮点边界误差，便于确定性比较与 JSON 输出。"""
    return round(float(value) + 0.0, digits)


def map_block_range_to_stripes(
    start_block: int, block_count: int, geometry: Geometry
) -> tuple[int, int, list[int]]:
    """把 ``[start_block, start_block + block_count)`` 映射为闭条带区间。

    返回 ``(stripe_lo, stripe_hi, stripe_indices)``。落在卷外的批次会被
    裁剪到合法条带范围；样本生成器保证不越界。
    """
    if block_count <= 0:
        raise ValueError(f"block_count must be positive, got {block_count}")
    end_block_exclusive = start_block + block_count
    first = geometry.block_to_stripe(max(0, start_block))
    last = geometry.block_to_stripe(min(geometry.total_blocks - 1, end_block_exclusive - 1))
    first = max(0, min(geometry.n_stripes - 1, first))
    last = max(0, min(geometry.n_stripes - 1, last))
    if first > last:
        first, last = last, first
    return first, last, list(range(first, last + 1))


def map_wavelength_to_stripes(
    wavelength_interval: Iterable[float], geometry: Geometry, tol_nm: float = 1e-6
) -> list[int]:
    """把波长区间 ``[wl_lo, wl_hi]`` 映射为波段相交的条带下标列表。

    条带波段按半开区间 ``[s_lo, s_hi)`` 处理：仅在边界点相接（如请求
    窗口恰好在条带分界波长结束）不算相交，与按块边界的映射保持一致。
    """
    wl_lo, wl_hi = sorted(float(x) for x in wavelength_interval)
    indices: list[int] = []
    for stripe_id in range(geometry.n_stripes):
        s_lo, s_hi = geometry.stripe_wavelength_range(stripe_id)
        if wl_hi > s_lo + tol_nm and wl_lo < s_hi - tol_nm:
            indices.append(stripe_id)
    return indices


def map_batch(batch: dict[str, Any], geometry: Geometry) -> dict[str, Any]:
    """映射单个批次，并交叉校验块映射与波长映射一致。"""
    start = int(batch["start_block"])
    count = int(batch["block_count"])
    stripe_lo, stripe_hi, indices = map_block_range_to_stripes(start, count, geometry)
    wl_indices = map_wavelength_to_stripes(batch["wavelength_nm"], geometry)
    consistent = wl_indices == indices
    return {
        "batch_id": batch["batch_id"],
        "instrument_id": batch["instrument_id"],
        "stripe_lo": stripe_lo,
        "stripe_hi": stripe_hi,
        "stripe_indices": indices,
        "stripe_interval": [stripe_lo, stripe_hi],
        "stripe_span": stripe_hi - stripe_lo + 1,
        "wavelength_stripe_indices": wl_indices,
        "mapping_consistent": consistent,
        "wavelength_nm": [_close_float(batch["wavelength_nm"][0], 3),
                          _close_float(batch["wavelength_nm"][1], 3)],
        "block_range": [start, start + count - 1],
        "block_count": count,
    }


def interval_relation(left: tuple[int, int], right: tuple[int, int]) -> str:
    """两个闭条带区间之间的关系：``full`` / ``partial`` / ``adjacent`` / ``disjoint``。"""
    l_lo, l_hi = left
    r_lo, r_hi = right
    if l_lo == r_lo and l_hi == r_hi:
        return "full"
    overlap_lo = max(l_lo, r_lo)
    overlap_hi = min(l_hi, r_hi)
    if overlap_lo <= overlap_hi:
        return "partial"
    if overlap_hi + 1 == overlap_lo or r_hi + 1 == l_lo:
        return "adjacent"
    return "disjoint"


def _member_relation(mapped_members: list[dict[str, Any]]) -> str:
    """判定合并组的总体重叠形态。

    - ``single``：只有一个成员；
    - ``full_overlap``：所有成员条带区间完全相同；
    - ``adjacent_only``：成员间没有相交，仅靠相邻被链入同组；
    - ``partial_intersection``：存在相交但不完全相同。
    """
    if len(mapped_members) == 1:
        return "single"
    intervals = [(m["stripe_lo"], m["stripe_hi"]) for m in mapped_members]
    all_same = all(iv == intervals[0] for iv in intervals)
    if all_same:
        return "full_overlap"
    has_overlap = False
    for i in range(len(intervals)):
        for j in range(i + 1, len(intervals)):
            if interval_relation(intervals[i], intervals[j]) in ("full", "partial"):
                has_overlap = True
    return "partial_intersection" if has_overlap else "adjacent_only"


def merge_mapped_items(
    mapped_items: list[dict[str, Any]],
    stripe_width_blocks: int,
    round_label: int | str | None = None,
    group_prefix: str = "G",
) -> list[dict[str, Any]]:
    """把已映射的批次条目合并为条带组。

    输入条目需包含 ``stripe_lo/stripe_hi`` 等字段（见 :func:`map_batch`）。
    重叠（相交）或相邻（下标差 1）的区间会被传递合并为一个并集区间。
    每个输出组给出合并前后条带数、节省条带/块数、成员批次与仪器列表、
    完全重叠/部分相交/仅相邻的区分记录。
    """
    ordered = sorted(
        mapped_items,
        key=lambda m: (int(m["stripe_lo"]), int(m["stripe_hi"]), str(m["batch_id"])),
    )
    groups: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    cur_lo: int | None = None
    cur_hi: int | None = None

    def flush() -> None:
        if not current:
            return
        assert cur_lo is not None and cur_hi is not None
        before_stripes = sum(int(m["stripe_span"]) for m in current)
        after_stripes = cur_hi - cur_lo + 1
        saved_stripes = before_stripes - after_stripes
        pair_relations: list[dict[str, Any]] = []
        for i in range(len(current)):
            for j in range(i + 1, len(current)):
                rel = interval_relation(
                    (current[i]["stripe_lo"], current[i]["stripe_hi"]),
                    (current[j]["stripe_lo"], current[j]["stripe_hi"]),
                )
                pair_relations.append(
                    {
                        "batch_a": current[i]["batch_id"],
                        "batch_b": current[j]["batch_id"],
                        "relation": rel,
                    }
                )
        instrument_ids = sorted({str(m["instrument_id"]) for m in current})
        group = {
            "group_id": f"{group_prefix}-{len(groups) + 1:03d}",
            "round": round_label,
            "stripe_interval": [cur_lo, cur_hi],
            "stripe_indices": list(range(cur_lo, cur_hi + 1)),
            "after_stripe_count": after_stripes,
            "before_stripe_count": before_stripes,
            "saved_stripes": saved_stripes,
            "saved_blocks": saved_stripes * stripe_width_blocks,
            "overlap_relation": _member_relation(current),
            "pair_relations": pair_relations,
            "member_batch_ids": [m["batch_id"] for m in current],
            "instrument_ids": instrument_ids,
            "members": [
                {
                    "batch_id": m["batch_id"],
                    "instrument_id": m["instrument_id"],
                    "stripe_interval": [m["stripe_lo"], m["stripe_hi"]],
                    "stripe_span": m["stripe_span"],
                    "block_count": int(m["block_count"]),
                    "wavelength_nm": m.get("wavelength_nm"),
                }
                for m in sorted(current, key=lambda m: str(m["batch_id"]))
            ],
        }
        groups.append(group)

    for item in ordered:
        lo = int(item["stripe_lo"])
        hi = int(item["stripe_hi"])
        if cur_lo is None:
            current = [item]
            cur_lo, cur_hi = lo, hi
        elif lo <= cur_hi + 1:
            current.append(item)
            cur_lo = min(cur_lo, lo)
            cur_hi = max(cur_hi, hi)
        else:
            flush()
            current = [item]
            cur_lo, cur_hi = lo, hi
    flush()
    return groups


def build_arrival_merge_plan(
    batches: list[dict[str, Any]], geometry: Geometry, stripe_width_blocks: int
) -> dict[str, Any]:
    """按到达轮次对批次分组，产出要求 3 的合并读取计划。"""
    by_round: dict[int, list[dict[str, Any]]] = {}
    for batch in batches:
        by_round.setdefault(int(batch["arrival_round"]), []).append(batch)

    round_plans: list[dict[str, Any]] = []
    for round_no in sorted(by_round):
        mapped = [map_batch(b, geometry) for b in sorted(by_round[round_no], key=lambda b: int(b["sequence"]))]
        groups = merge_mapped_items(
            mapped,
            stripe_width_blocks,
            round_label=round_no,
            group_prefix=f"R{round_no}",
        )
        round_plans.append(
            {
                "arrival_round": round_no,
                "batch_ids": [b["batch_id"] for b in sorted(by_round[round_no], key=lambda b: int(b["sequence"]))],
                "groups": groups,
            }
        )
    return {
        "schema": SCHEMA_VERSION,
        "stripe_width_blocks": stripe_width_blocks,
        "n_stripes": geometry.n_stripes,
        "round_plans": round_plans,
    }


def merge_dispatched_batches(
    dispatched_batches: list[dict[str, Any]], geometry: Geometry
) -> list[dict[str, Any]]:
    """对某派出轮次实际派出的批次做合并，供查询接口返回轮内合并区间。"""
    mapped = [map_batch(b, geometry) for b in dispatched_batches]
    return merge_mapped_items(
        mapped,
        geometry.stripe_width_blocks,
        round_label=None,
        group_prefix="D",
    )
