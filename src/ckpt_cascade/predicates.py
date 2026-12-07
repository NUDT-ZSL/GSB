"""过滤谓词、三值逻辑求值与选择率排序。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from . import SOURCE_RT, SOURCE_BF, SOURCE_MN
from .model import ColumnBlock

TRI_TRUE = 1
TRI_FALSE = 0
TRI_UNKNOWN = -1

PredicateEval = Callable[[ColumnBlock, np.ndarray], np.ndarray]


@dataclass
class Predicate:
    """一个级联过滤算子。

    ``evaluate`` 只接收上一级仍为真的行在当前块内的下标 ``active``，
    返回与 ``active`` 等长的三值数组（1 真 / 0 假 / -1 未知）。
    """

    id: str
    label: str
    evaluate: PredicateEval
    estimated_ref_rows: int | None = None
    estimated_match_rows: int | None = None

    def estimated_selectivity(self) -> float | None:
        if not self.estimated_ref_rows:
            return None
        match = self.estimated_match_rows or 0
        return match / self.estimated_ref_rows

    def standalone_matches(self, block: ColumnBlock) -> tuple[int, int, int]:
        """对整块独立求值，返回 (真, 假, 未知) 计数。"""
        active = np.arange(block.n, dtype=np.int64)
        tri = self.evaluate(block, active)
        return int((tri == TRI_TRUE).sum()), int((tri == TRI_FALSE).sum()), int(
            (tri == TRI_UNKNOWN).sum()
        )


def _identity_complete(block: ColumnBlock, active: np.ndarray) -> np.ndarray:
    cols = block.cols
    tri = np.full(active.shape[0], TRI_TRUE, dtype=np.int8)
    for column in ("train_id", "stage", "checkpoint_id", "item"):
        values = cols[column][active]
        empty = np.array(
            [value is None or str(value).strip() == "" for value in values],
            dtype=bool,
        )
        tri[empty] = TRI_FALSE
    return tri


def _source_resolved(block: ColumnBlock, active: np.ndarray) -> np.ndarray:
    codes = block.cols["source"][active]
    tri = np.where(codes > 0, TRI_TRUE, TRI_FALSE).astype(np.int8)
    return tri


def _build_range_arrays(item_values: np.ndarray, item_ranges: dict[str, list[float]]):
    lows = np.full(item_values.shape[0], np.nan, dtype=np.float64)
    highs = np.full(item_values.shape[0], np.nan, dtype=np.float64)
    known = np.zeros(item_values.shape[0], dtype=bool)
    for index, item in enumerate(item_values):
        if item is None:
            continue
        bounds = item_ranges.get(str(item))
        if bounds is not None:
            lows[index] = float(bounds[0])
            highs[index] = float(bounds[1])
            known[index] = True
    return lows, highs, known


def make_anomaly_signal(item_ranges: dict[str, list[float]]) -> PredicateEval:
    """异常信号谓词（析取式，三值逻辑）。

    命中条件（任一为真即真）：
    1. 来源标记与链路补传证据冲突；
    2. 测量值为空（空值缺失本身是异常）；
    3. 测量值超出检测项有效量程。
    检测项无量程定义时返回未知，交由级联账目显式暴露。
    """

    def evaluate(block: ColumnBlock, active: np.ndarray) -> np.ndarray:
        cols = block.cols
        conflict = cols["source_conflict"][active]
        values = cols["value"][active]
        items = cols["item"][active]
        tri = np.full(active.shape[0], TRI_FALSE, dtype=np.int8)

        tri[conflict] = TRI_TRUE

        nan_mask = np.isnan(values)
        tri[nan_mask & ~conflict] = TRI_TRUE

        lows, highs, known = _build_range_arrays(items, item_ranges)
        present = ~nan_mask
        out_of_range = present & known & ((values < lows) | (values > highs))
        in_range = present & known & ~out_of_range
        unknown_item = present & ~known

        tri[out_of_range & ~conflict] = TRI_TRUE
        tri[in_range & ~conflict & ~nan_mask] = TRI_FALSE
        tri[unknown_item & ~conflict] = TRI_UNKNOWN
        return tri

    return evaluate


def build_registry(item_ranges: dict[str, list[float]]) -> dict[str, Predicate]:
    return {
        "L_SIGNAL": Predicate(
            id="L_SIGNAL",
            label="异常信号成立（超量程/空测量/来源冲突）",
            evaluate=make_anomaly_signal(item_ranges),
        ),
        "L_SOURCE": Predicate(
            id="L_SOURCE",
            label="来源标记可归一解析",
            evaluate=_source_resolved,
        ),
        "L_IDENTITY": Predicate(
            id="L_IDENTITY",
            label="列车/阶段/卡口/检测项身份完整",
            evaluate=_identity_complete,
        ),
    }


def order_chain(
    spec_entries: list[dict],
    registry: dict[str, Predicate],
) -> list[Predicate]:
    """按估算选择率升序排列谓词（选择率相同按 id 稳定排序）。"""
    ordered: list[Predicate] = []
    for entry in spec_entries:
        predicate_id = entry["id"]
        if predicate_id not in registry:
            raise KeyError(f"配置引用了未知过滤谓词: {predicate_id}")
        predicate = registry[predicate_id]
        if "reference_rows" in entry and entry["reference_rows"] is not None:
            predicate.estimated_ref_rows = int(entry["reference_rows"])
        if "matched_rows" in entry and entry["matched_rows"] is not None:
            predicate.estimated_match_rows = int(entry["matched_rows"])
        if entry.get("label"):
            predicate.label = str(entry["label"])
        ordered.append(predicate)
    ordered.sort(key=lambda pred: (pred.estimated_selectivity() is None, pred.estimated_selectivity() or 0.0, pred.id))
    return ordered


def make_drop_backfill_predicate(base: Predicate) -> Predicate:
    """故障注入：包装一个级联级，把补传行在该级强制清位。

    用于验收“偏差定位”演练：模拟旧工具/错误编码级别把补传行选择位清零
    的缺陷，独立逐行重算应在首个不一致批号与过滤级捕获。
    """

    def evaluate(block: ColumnBlock, active: np.ndarray) -> np.ndarray:
        tri = base.evaluate(block, active).copy()
        backfill = block.cols["is_backfill"][active]
        tri[backfill] = TRI_FALSE
        return tri

    return Predicate(
        id=base.id,
        label=f"[故障注入] {base.label}（补传行被强制清位）",
        evaluate=evaluate,
        estimated_ref_rows=base.estimated_ref_rows,
        estimated_match_rows=base.estimated_match_rows,
    )


def source_canonical_name(code: int) -> str:
    from . import SOURCE_CODE_TO_CANONICAL

    return SOURCE_CODE_TO_CANONICAL.get(int(code), SOURCE_UNKNOWN)


__all__ = [
    "Predicate",
    "TRI_TRUE",
    "TRI_FALSE",
    "TRI_UNKNOWN",
    "build_registry",
    "order_chain",
    "make_drop_backfill_predicate",
    "source_canonical_name",
    "SOURCE_RT",
    "SOURCE_BF",
    "SOURCE_MN",
]
