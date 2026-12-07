"""选择向量在级联算子链上的逐级收缩传播（NumPy 向量化）。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import ColumnBlock
from .predicates import Predicate, TRI_TRUE, TRI_FALSE, TRI_UNKNOWN


def pack_bitmap(mask: np.ndarray) -> bytes:
    """布尔选择向量打包为行号位图字节（每字节 8 行，高位在前，末字节补零）。"""
    return np.packbits(np.asarray(mask, dtype=bool)).tobytes()


def bitmap_hex(mask: np.ndarray) -> str:
    return pack_bitmap(mask).hex()


def unpack_bitmap_hex(hex_text: str, n: int) -> np.ndarray:
    """把 ``bitmap_hex`` 还原为长度 n 的布尔向量。"""
    if not hex_text:
        return np.zeros(n, dtype=bool)
    raw = bytes.fromhex(hex_text)
    bits = np.unpackbits(np.frombuffer(raw, dtype=np.uint8))
    return bits[:n].astype(bool)


@dataclass
class LevelTrace:
    order: int
    level_id: str
    label: str
    n_rows: int
    rows_in: int
    tri_true: int
    tri_false: int
    tri_unknown: int
    survivors: np.ndarray
    bitmap_hex: str
    packed_bytes: int
    bool_vector_bytes: int
    selectivity_after: float
    removed_count: int
    bf_rows_in: int
    bf_survivors: int
    bf_removed: int
    removed_row_ids: list[int] = field(default_factory=list)

    def to_account(self) -> dict:
        return {
            "order": self.order,
            "level_id": self.level_id,
            "label": self.label,
            "n_rows": self.n_rows,
            "rows_in": self.rows_in,
            "tri_true": self.tri_true,
            "tri_false": self.tri_false,
            "tri_unknown": self.tri_unknown,
            "survivors_count": int(self.survivors.sum()),
            "selectivity_after": round(self.selectivity_after, 6),
            "contraction": self.removed_count,
            "bitmap_hex": self.bitmap_hex,
            "vector_bytes": self.packed_bytes,
            "packed_bitmap_bytes": self.packed_bytes,
            "bool_vector_bytes": self.bool_vector_bytes,
            "bf_rows_in": self.bf_rows_in,
            "bf_survivors": self.bf_survivors,
            "bf_removed": self.bf_removed,
            "removed_row_ids": self.removed_row_ids,
        }


@dataclass
class CascadeResult:
    block_id: str
    n: int
    levels: list[LevelTrace]
    final_sel: np.ndarray
    initial_bitmap_hex: str
    initial_vector_bytes: int

    @property
    def final_row_ids(self) -> np.ndarray:
        return np.flatnonzero(self.final_sel).astype(np.int64)

    def level_by_id(self, level_id: str) -> LevelTrace | None:
        for trace in self.levels:
            if trace.level_id == level_id:
                return trace
        return None


def run_cascade(block: ColumnBlock, chain: list[Predicate]) -> CascadeResult:
    """按链顺序逐级收缩选择向量。

    每一级只对 ``prev`` 仍为真的行求值；三值结果中只有 ``TRUE`` 进入
    下一级向量，``FALSE`` 与 ``UNKNOWN`` 均在该级被收缩并计入账目。
    求值完全基于块内列数组与行下标，不依赖到达顺序，因此补传行不会因
    晚到或乱序被误清位（是否保留只由其字段值与谓词决定）。
    """
    n = block.n
    prev = np.ones(n, dtype=bool)
    initial_packed = pack_bitmap(prev)
    initial_hex = initial_packed.hex()
    levels: list[LevelTrace] = []
    backfill = block.cols["is_backfill"]

    for order, predicate in enumerate(chain):
        active = np.flatnonzero(prev).astype(np.int64)
        tri = predicate.evaluate(block, active) if active.size else np.empty(0, dtype=np.int8)
        if tri.shape[0] != active.shape[0]:
            raise RuntimeError(
                f"谓词 {predicate.id} 返回长度 {tri.shape[0]}，与活动行数 {active.shape[0]} 不一致"
            )

        now = np.zeros(n, dtype=bool)
        true_mask = tri == TRI_TRUE
        now[active[true_mask]] = True

        removed_mask = prev & ~now
        removed_ids = np.flatnonzero(removed_mask).astype(np.int64)
        packed = pack_bitmap(now)

        bf_in = int((backfill & prev).sum())
        bf_survive = int((backfill & now).sum())

        trace = LevelTrace(
            order=order,
            level_id=predicate.id,
            label=predicate.label,
            n_rows=n,
            rows_in=int(active.size),
            tri_true=int((tri == TRI_TRUE).sum()),
            tri_false=int((tri == TRI_FALSE).sum()),
            tri_unknown=int((tri == TRI_UNKNOWN).sum()),
            survivors=now,
            bitmap_hex=packed.hex(),
            packed_bytes=len(packed),
            bool_vector_bytes=n,
            selectivity_after=float(now.sum()) / n if n else 0.0,
            removed_count=int(removed_ids.size),
            bf_rows_in=bf_in,
            bf_survivors=bf_survive,
            bf_removed=bf_in - bf_survive,
            removed_row_ids=[int(row_id) for row_id in removed_ids],
        )
        levels.append(trace)
        prev = now

    return CascadeResult(
        block_id=block.block_id,
        n=n,
        levels=levels,
        final_sel=prev,
        initial_bitmap_hex=initial_hex,
        initial_vector_bytes=len(initial_packed),
    )


def selection_sequence(mask: np.ndarray) -> str:
    """逐行选择序列：1 表示命中，0 表示被收缩；空块返回空串。"""
    return "".join("1" if bool(value) else "0" for value in np.asarray(mask, dtype=bool))
