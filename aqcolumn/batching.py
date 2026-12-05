"""Batch-size driven vectorized evaluation.

The same :class:`~aqcolumn.engine.Table` columns are reused for every batch
size in the requested sequence; only the slicing changes, making batch size
the single explanatory variable.  Each batch records its state:

* ``empty``          - no rows were handed to the batch,
* ``all_selected``   - every input row survived all cascade levels,
* ``none_selected``  - no input row survived,
* ``partial``        - some but not all rows survived.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import bitset
from .engine import LevelResult, PlannedLevel, run_cascade
from .engine import Table

STATE_EMPTY = "empty"
STATE_ALL = "all_selected"
STATE_NONE = "none_selected"
STATE_PARTIAL = "partial"


@dataclass
class BatchRecord:
    batch_size: int
    batch_index: int
    global_start: int
    global_end: int
    input_rows: int
    state: str
    selected_global_rows: tuple[int, ...]
    levels: list[LevelResult]
    selection_vector_bytes: int
    null_vector_bytes: int


@dataclass
class BatchRun:
    batch_size: int
    records: list[BatchRecord] = field(default_factory=list)
    total_vector_bytes: int = 0


def _classify(input_rows: int, selected_rows: int) -> str:
    if input_rows == 0:
        return STATE_EMPTY
    if selected_rows == 0:
        return STATE_NONE
    if selected_rows == input_rows:
        return STATE_ALL
    return STATE_PARTIAL


def run_batches(
    table: Table,
    planned: list[PlannedLevel],
    batch_sizes: list[int],
) -> list[BatchRun]:
    runs: list[BatchRun] = []
    for batch_size in batch_sizes:
        if batch_size <= 0:
            raise ValueError("batch sizes must be positive integers")
        run = BatchRun(batch_size=batch_size)
        start = 0
        batch_index = 0
        while start < table.n_rows:
            end = min(start + batch_size, table.n_rows)
            rows = np.arange(start, end, dtype=np.int64)
            levels = run_cascade(table, planned, rows=rows)
            final = levels[-1]
            selected_global = final.selected_global_rows
            state = _classify(rows.size, len(selected_global))
            record = BatchRecord(
                batch_size=batch_size,
                batch_index=batch_index,
                global_start=start,
                global_end=end,
                input_rows=rows.size,
                state=state,
                selected_global_rows=selected_global,
                levels=levels,
                selection_vector_bytes=sum(level.vector_bytes for level in levels),
                null_vector_bytes=sum(
                    bitset.vector_bytes(level.evaluated_rows) for level in levels
                ),
            )
            run.records.append(record)
            run.total_vector_bytes += (
                record.selection_vector_bytes + record.null_vector_bytes
            )
            start = end
            batch_index += 1

        # A documented terminal empty batch makes the empty-batch state
        # observable whenever the table divides evenly by the batch size,
        # without altering any selected row.
        if table.n_rows % batch_size == 0:
            empty_rows = np.zeros(0, dtype=np.int64)
            empty_levels = run_cascade(table, planned, rows=empty_rows)
            run.records.append(
                BatchRecord(
                    batch_size=batch_size,
                    batch_index=batch_index,
                    global_start=table.n_rows,
                    global_end=table.n_rows,
                    input_rows=0,
                    state=STATE_EMPTY,
                    selected_global_rows=(),
                    levels=empty_levels,
                    selection_vector_bytes=0,
                    null_vector_bytes=0,
                )
            )
        runs.append(run)
    return runs


def materialized_selection(run: BatchRun) -> tuple[int, ...]:
    """Concatenate every batch's selected rows in global order."""
    selected: list[int] = []
    for record in run.records:
        selected.extend(record.selected_global_rows)
    return tuple(sorted(selected))
