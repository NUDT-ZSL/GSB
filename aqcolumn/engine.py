"""Vectorized three-valued-logic filter engine with cascade propagation."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import bitset
from .expression import Node, iter_leaves, top_level_conjuncts
from .schema import UnifiedBlock

# Three-valued logic states.
TRI_TRUE = 1
TRI_FALSE = 0
TRI_NULL = -1


@dataclass
class Table:
    """All normalized blocks concatenated into one global columnar table."""

    columns: dict[str, np.ndarray]
    null_masks: dict[str, np.ndarray]
    block_ids: np.ndarray  # block id per global row
    block_offsets: dict[str, int]
    block_row_counts: dict[str, int]
    n_rows: int
    versions: dict[str, str]

    @classmethod
    def from_blocks(cls, blocks: list[UnifiedBlock]) -> "Table":
        if not blocks:
            raise ValueError("at least one normalized block is required")
        column_names = list(blocks[0].columns)
        columns = {
            name: np.concatenate([block.columns[name] for block in blocks])
            for name in column_names
        }
        null_masks = {
            name: np.concatenate([block.null_masks[name] for block in blocks])
            for name in column_names
        }
        block_ids = np.concatenate(
            [np.full(block.n_rows, block.block_id, dtype=object) for block in blocks]
        )
        offsets: dict[str, int] = {}
        counts: dict[str, int] = {}
        versions: dict[str, str] = {}
        cursor = 0
        for block in blocks:
            offsets[block.block_id] = cursor
            counts[block.block_id] = block.n_rows
            versions[block.block_id] = block.version
            cursor += block.n_rows
        return cls(
            columns=columns,
            null_masks=null_masks,
            block_ids=block_ids,
            block_offsets=offsets,
            block_row_counts=counts,
            n_rows=cursor,
            versions=versions,
        )

    def local_position(self, global_id: int) -> tuple[str, int]:
        block_id = str(self.block_ids[global_id])
        return block_id, global_id - self.block_offsets[block_id]


# ---------------------------------------------------------------------------
# Three-valued-logic expression evaluation
# ---------------------------------------------------------------------------

def _compare_tri(column: np.ndarray, null_mask: np.ndarray, op: str, value) -> np.ndarray:
    result = np.full(column.shape[0], TRI_NULL, dtype=np.int8)
    present = ~null_mask
    safe_column = column[present]
    if op == "eq":
        decided = safe_column == value
    elif op == "ne":
        decided = safe_column != value
    elif op == "lt":
        decided = safe_column < value
    elif op == "le":
        decided = safe_column <= value
    elif op == "gt":
        decided = safe_column > value
    else:  # ge
        decided = safe_column >= value
    result[present] = np.where(decided, TRI_TRUE, TRI_FALSE).astype(np.int8)
    return result


def _not_tri(values: np.ndarray) -> np.ndarray:
    out = values.copy()
    out[values == TRI_TRUE] = TRI_FALSE
    out[values == TRI_FALSE] = TRI_TRUE
    # TRI_NULL stays TRI_NULL.
    return out


def _and_tri(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    out = np.full(left.shape[0], TRI_NULL, dtype=np.int8)
    any_false = (left == TRI_FALSE) | (right == TRI_FALSE)
    both_true = (left == TRI_TRUE) & (right == TRI_TRUE)
    out[any_false] = TRI_FALSE
    out[both_true] = TRI_TRUE
    return out


def _or_tri(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    out = np.full(left.shape[0], dtype=np.int8, fill_value=TRI_NULL)
    any_true = (left == TRI_TRUE) | (right == TRI_TRUE)
    both_false = (left == TRI_FALSE) & (right == TRI_FALSE)
    out[any_true] = TRI_TRUE
    out[both_false] = TRI_FALSE
    return out


def evaluate_tri(node: Node, table: Table) -> np.ndarray:
    """Vectorized three-valued evaluation over the whole table."""
    if node.is_leaf():
        assert node.col is not None
        return _compare_tri(
            table.columns[node.col], table.null_masks[node.col], node.op, node.value
        )
    if node.op == "not":
        return _not_tri(evaluate_tri(node.nodes[0], table))
    children = [evaluate_tri(child, table) for child in node.nodes]
    combiner = _and_tri if node.op == "and" else _or_tri
    result = children[0]
    for child in children[1:]:
        result = combiner(result, child)
    return result


def evaluate_tri_on_rows(node: Node, table: Table, rows: np.ndarray) -> np.ndarray:
    """Evaluate only the supplied global rows; null rows yield TRI_NULL."""
    if rows.size == 0:
        return np.zeros(0, dtype=np.int8)
    if node.is_leaf():
        assert node.col is not None
        column = table.columns[node.col][rows]
        null_mask = table.null_masks[node.col][rows]
        return _compare_tri(column, null_mask, node.op, node.value)
    if node.op == "not":
        return _not_tri(evaluate_tri_on_rows(node.nodes[0], table, rows))
    children = [evaluate_tri_on_rows(child, table, rows) for child in node.nodes]
    combiner = _and_tri if node.op == "and" else _or_tri
    result = children[0]
    for child in children[1:]:
        result = combiner(result, child)
    return result


def scalar_evaluate(node: Node, values: dict[str, object], nulls: dict[str, bool]) -> int:
    """Independent scalar 3VL evaluator used for row-by-row acceptance checks."""
    if node.is_leaf():
        assert node.col is not None
        if nulls[node.col]:
            return TRI_NULL
        actual = values[node.col]
        if node.op == "eq":
            decided = actual == node.value
        elif node.op == "ne":
            decided = actual != node.value
        elif node.op == "lt":
            decided = actual < node.value
        elif node.op == "le":
            decided = actual <= node.value
        elif node.op == "gt":
            decided = actual > node.value
        else:  # ge
            decided = actual >= node.value
        return TRI_TRUE if decided else TRI_FALSE
    if node.op == "not":
        child = scalar_evaluate(node.nodes[0], values, nulls)
        if child == TRI_NULL:
            return TRI_NULL
        return TRI_FALSE if child == TRI_TRUE else TRI_TRUE
    states = [scalar_evaluate(child, values, nulls) for child in node.nodes]
    if node.op == "and":
        if TRI_FALSE in states:
            return TRI_FALSE
        if all(state == TRI_TRUE for state in states):
            return TRI_TRUE
        return TRI_NULL
    if TRI_TRUE in states:
        return TRI_TRUE
    if all(state == TRI_FALSE for state in states):
        return TRI_FALSE
    return TRI_NULL


# ---------------------------------------------------------------------------
# Selectivity estimation and cascade planning
# ---------------------------------------------------------------------------

SAMPLE_MIN = 32


def estimate_selectivity(node: Node, table: Table) -> tuple[float, int]:
    """Deterministic fixed-stride sampling estimate of TRUE selectivity."""
    if table.n_rows <= SAMPLE_MIN:
        sample_rows = np.arange(table.n_rows, dtype=np.int64)
    else:
        stride = max(1, table.n_rows // SAMPLE_MIN)
        sample_rows = np.arange(0, table.n_rows, stride, dtype=np.int64)[:SAMPLE_MIN]
    tri = evaluate_tri_on_rows(node, table, sample_rows)
    true_count = int(np.count_nonzero(tri == TRI_TRUE))
    return true_count / sample_rows.size, int(sample_rows.size)


@dataclass
class PlannedLevel:
    order: int
    node: Node
    estimated_selectivity: float
    sample_size: int
    leaf_predicates: list[Node] = field(default_factory=list)


def plan_cascade(root: Node, table: Table) -> list[PlannedLevel]:
    """Order top-level conjuncts by estimated selectivity, high to low."""
    planned: list[PlannedLevel] = []
    for order, conjunct in enumerate(top_level_conjuncts(root)):
        selectivity, sample_size = estimate_selectivity(conjunct, table)
        planned.append(
            PlannedLevel(
                order=order,
                node=conjunct,
                estimated_selectivity=selectivity,
                sample_size=sample_size,
                leaf_predicates=iter_leaves(conjunct),
            )
        )
    planned.sort(key=lambda level: (-level.estimated_selectivity, level.order))
    for index, level in enumerate(planned):
        level.order = index
    return planned


# ---------------------------------------------------------------------------
# Cascade execution
# ---------------------------------------------------------------------------


@dataclass
class LevelResult:
    order: int
    node: Node
    estimated_selectivity: float
    input_width: int
    evaluated_rows: int
    selected_rows: int
    null_eliminated: int
    cumulative_selectivity: float
    selected_bitmap: bytes
    null_bitmap: bytes
    vector_bytes: int
    per_predicate_nulls: dict[str, int]
    input_global_rows: tuple[int, ...] = ()
    selected_global_rows: tuple[int, ...] = ()

    def expression(self) -> dict:
        return self.node.to_dict()


def _predicate_null_counts(node: Node, table: Table, rows: np.ndarray) -> dict[str, int]:
    counts: dict[str, int] = {}
    for leaf in iter_leaves(node):
        assert leaf.col is not None
        if rows.size == 0:
            counts[f"{leaf.col} {leaf.op} {leaf.value}"] = 0
        else:
            counts[f"{leaf.col} {leaf.op} {leaf.value}"] = int(
                np.count_nonzero(table.null_masks[leaf.col][rows])
            )
    return counts


def run_cascade(
    table: Table, planned: list[PlannedLevel], rows: np.ndarray | None = None
) -> list[LevelResult]:
    """Shrink the selection bitmap through the planned operator chain.

    When ``rows`` is supplied the cascade runs on that explicit row subset
    (used by the batch driver); bitmaps are always indexed relative to the
    supplied subset so batch byte accounting stays self-contained.
    """
    current_rows = (
        np.arange(table.n_rows, dtype=np.int64) if rows is None else np.asarray(rows)
    )
    scope_size = current_rows.size
    results: list[LevelResult] = []

    for level in planned:
        level_input_rows = current_rows
        tri = evaluate_tri_on_rows(level.node, table, current_rows)
        keep_local = tri == TRI_TRUE
        null_local = tri == TRI_NULL
        next_rows = current_rows[keep_local]

        selected_bitmap = bitset.pack(keep_local)
        null_bitmap = bitset.pack(null_local)
        result = LevelResult(
            order=level.order,
            node=level.node,
            estimated_selectivity=level.estimated_selectivity,
            input_width=int(level_input_rows.size),
            evaluated_rows=int(current_rows.size),
            selected_rows=int(keep_local.sum()),
            null_eliminated=int(null_local.sum()),
            cumulative_selectivity=(
                float(keep_local.sum()) / scope_size if scope_size else 0.0
            ),
            selected_bitmap=selected_bitmap,
            null_bitmap=null_bitmap,
            vector_bytes=bitset.vector_bytes(current_rows.size),
            per_predicate_nulls=_predicate_null_counts(
                level.node, table, level_input_rows
            ),
            input_global_rows=tuple(int(row) for row in level_input_rows),
            selected_global_rows=tuple(int(row) for row in next_rows),
        )
        results.append(result)
        current_rows = next_rows
    return results


def final_selected_rows(table: Table, root: Node) -> np.ndarray:
    """Independent whole-table vectorized result used for batch verification."""
    tri = evaluate_tri(root, table)
    return np.flatnonzero(tri == TRI_TRUE).astype(np.int64)


def row_by_row_selected(table: Table, root: Node) -> np.ndarray:
    """Pure-Python scalar reference evaluation of every row."""
    selected: list[int] = []
    column_names = list(table.columns)
    for row_id in range(table.n_rows):
        values = {name: table.columns[name][row_id].item() for name in column_names}
        nulls = {
            name: bool(table.null_masks[name][row_id]) for name in column_names
        }
        if scalar_evaluate(root, values, nulls) == TRI_TRUE:
            selected.append(row_id)
    return np.asarray(selected, dtype=np.int64)
