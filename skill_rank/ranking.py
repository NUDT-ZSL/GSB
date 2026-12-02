from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

import numpy as np


@dataclass(frozen=True)
class RankedSkill:
    category: str
    skill_name: str
    heat: int
    row_number: int
    rank: int
    tie_start: int
    tie_size: int
    tie_ordinal: int
    window_start: int
    window_end: int
    window_size: int
    window_quantile: float
    is_tail_window: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "skill_name": self.skill_name,
            "heat": self.heat,
            "row_number": self.row_number,
            "rank": self.rank,
            "tie_start": self.tie_start,
            "tie_size": self.tie_size,
            "tie_ordinal": self.tie_ordinal,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "window_size": self.window_size,
            "window_quantile": self.window_quantile,
            "is_tail_window": self.is_tail_window,
        }


@dataclass(frozen=True)
class SkillMove:
    skill_name: str
    change_type: str
    old_heat: int | None
    new_heat: int | None
    old_row_number: int | None
    new_row_number: int | None
    old_rank: int | None
    new_rank: int | None
    old_tie_size: int | None
    new_tie_size: int | None
    row_number_delta: int
    rank_delta: int

    def to_dict(self) -> dict[str, object]:
        return {
            "skill_name": self.skill_name,
            "change_type": self.change_type,
            "old_heat": self.old_heat,
            "new_heat": self.new_heat,
            "old_row_number": self.old_row_number,
            "new_row_number": self.new_row_number,
            "old_rank": self.old_rank,
            "new_rank": self.new_rank,
            "old_tie_size": self.old_tie_size,
            "new_tie_size": self.new_tie_size,
            "row_number_delta": self.row_number_delta,
            "rank_delta": self.rank_delta,
        }


@dataclass(frozen=True)
class ReorderSummary:
    category: str
    old_size: int
    new_size: int
    input_skill_count: int
    resorted_element_count: int
    reorder_old_start: int
    reorder_old_end: int
    reorder_new_start: int
    reorder_new_end: int
    sequence_offset: int
    max_abs_row_number_delta: int
    max_abs_rank_delta: int
    moves: tuple[SkillMove, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "old_size": self.old_size,
            "new_size": self.new_size,
            "input_skill_count": self.input_skill_count,
            "resorted_element_count": self.resorted_element_count,
            "reorder_old_start": self.reorder_old_start,
            "reorder_old_end": self.reorder_old_end,
            "reorder_new_start": self.reorder_new_start,
            "reorder_new_end": self.reorder_new_end,
            "sequence_offset": self.sequence_offset,
            "max_abs_row_number_delta": self.max_abs_row_number_delta,
            "max_abs_rank_delta": self.max_abs_rank_delta,
            "moves": [move.to_dict() for move in self.moves],
        }


def _normalise_entries(entries: Iterable[tuple[str, int]]) -> list[tuple[str, int]]:
    normalised: list[tuple[str, int]] = []
    names: set[str] = set()
    for name, heat in entries:
        skill_name = str(name)
        if not skill_name:
            raise ValueError("skill name must not be empty")
        if skill_name in names:
            raise ValueError(f"duplicate skill in partition: {skill_name}")
        value = int(heat)
        if value < 0:
            raise ValueError("heat must be non-negative")
        names.add(skill_name)
        normalised.append((skill_name, value))
    return normalised


def rank_partition(
    category: str,
    entries: Iterable[tuple[str, int]],
    *,
    window_width: int,
    quantile: float,
) -> list[RankedSkill]:
    """Rank a partition and attach a forward sliding-window quantile per row.

    The ordered index uses heat descending, then skill name ascending. RANK uses
    competition ranking, so tied rows share a rank and the next rank jumps by
    the size of the tie group. Each row starts a window of at most
    ``window_width`` rows; the final partial window is explicitly marked.
    """

    if window_width < 1:
        raise ValueError("window_width must be >= 1")
    if not 0.0 <= quantile <= 1.0:
        raise ValueError("quantile must be in [0, 1]")

    ordered = sorted(_normalise_entries(entries), key=lambda item: (-item[1], item[0]))
    if not ordered:
        return []

    names = [item[0] for item in ordered]
    heat_values = np.asarray([item[1] for item in ordered], dtype=np.int64)
    size = len(ordered)

    starts = np.concatenate((np.asarray([0], dtype=np.int64), np.flatnonzero(np.diff(heat_values) != 0) + 1))
    ends = np.concatenate((starts[1:], np.asarray([size], dtype=np.int64)))
    group_sizes = ends - starts
    ranks = np.repeat(starts + 1, group_sizes).astype(np.int64)
    tie_starts = ranks
    tie_sizes = np.repeat(group_sizes, group_sizes).astype(np.int64)
    ordinals = np.arange(size, dtype=np.int64) - np.repeat(starts, group_sizes) + 1

    row_numbers = np.arange(1, size + 1, dtype=np.int64)
    window_starts = np.arange(size, dtype=np.int64)
    window_ends = np.minimum(window_starts + window_width, size)
    window_sizes = window_ends - window_starts

    quantiles = np.empty(size, dtype=np.float64)
    for index in range(size):
        values = heat_values[window_starts[index] : window_ends[index]]
        quantiles[index] = float(np.quantile(values, quantile, method="linear"))

    tail_flags = (window_ends == size) & (window_sizes < window_width)
    rows: list[RankedSkill] = []
    for index in range(size):
        rows.append(
            RankedSkill(
                category=category,
                skill_name=names[index],
                heat=int(heat_values[index]),
                row_number=int(row_numbers[index]),
                rank=int(ranks[index]),
                tie_start=int(tie_starts[index]),
                tie_size=int(tie_sizes[index]),
                tie_ordinal=int(ordinals[index]),
                window_start=int(window_starts[index]) + 1,
                window_end=int(window_ends[index]),
                window_size=int(window_sizes[index]),
                window_quantile=float(quantiles[index]),
                is_tail_window=bool(tail_flags[index]),
            )
        )
    return rows


def _rank_key(row: RankedSkill) -> tuple[int, str]:
    return (-row.heat, row.skill_name)


def _anchored_insertion(
    keys: Sequence[tuple[int, str]], target: tuple[int, str]
) -> int:
    """Return a 1-based insertion slot, where len(keys)+1 means after the end."""

    return bisect.bisect_left(keys, target) + 1


def increment_partition(
    category: str,
    old_rows: Sequence[RankedSkill],
    batch_totals: Mapping[str, int],
    *,
    window_width: int,
    quantile: float,
    merge_policy: str,
) -> tuple[list[RankedSkill], ReorderSummary]:
    if merge_policy not in {"sum", "replace"}:
        raise ValueError("merge_policy must be 'sum' or 'replace'")

    old_by_name = {row.skill_name: row for row in old_rows}
    old_keys = [_rank_key(row) for row in old_rows]
    new_heat = {name: row.heat for name, row in old_by_name.items()}
    for skill_name, batch_heat in batch_totals.items():
        if merge_policy == "sum":
            new_heat[skill_name] = new_heat.get(skill_name, 0) + int(batch_heat)
        else:
            new_heat[skill_name] = int(batch_heat)

    new_rows = rank_partition(
        category,
        new_heat.items(),
        window_width=window_width,
        quantile=quantile,
    )
    new_by_name = {row.skill_name: row for row in new_rows}
    new_keys = [_rank_key(row) for row in new_rows]

    changes: list[SkillMove] = []
    anchors_old: list[int] = []
    anchors_new: list[int] = []
    all_names = sorted(set(old_by_name) | set(new_by_name))
    for skill_name in all_names:
        old = old_by_name.get(skill_name)
        new = new_by_name.get(skill_name)
        if old is not None and new is not None:
            if (
                old.heat == new.heat
                and old.row_number == new.row_number
                and old.rank == new.rank
                and old.tie_size == new.tie_size
            ):
                continue
            change_type = "updated"
            old_position = old.row_number
            new_position = new.row_number
        elif old is None and new is not None:
            change_type = "inserted"
            old_position = None
            new_position = new.row_number
        elif old is not None and new is None:
            change_type = "removed"
            old_position = old.row_number
            new_position = None
        else:
            continue

        anchored_old = (
            old_position
            if old_position is not None
            else _anchored_insertion(old_keys, _rank_key(new))
        )
        anchored_new = (
            new_position
            if new_position is not None
            else _anchored_insertion(new_keys, _rank_key(old))
        )
        anchors_old.append(anchored_old)
        anchors_new.append(anchored_new)
        changes.append(
            SkillMove(
                skill_name=skill_name,
                change_type=change_type,
                old_heat=old.heat if old else None,
                new_heat=new.heat if new else None,
                old_row_number=old.row_number if old else None,
                new_row_number=new.row_number if new else None,
                old_rank=old.rank if old else None,
                new_rank=new.rank if new else None,
                old_tie_size=old.tie_size if old else None,
                new_tie_size=new.tie_size if new else None,
                row_number_delta=(new.row_number - old.row_number)
                if old is not None and new is not None
                else (new.row_number if new is not None else -old.row_number),
                rank_delta=(new.rank - old.rank)
                if old is not None and new is not None
                else (new.rank if new is not None else -old.rank),
            )
        )

    if anchors_old and old_rows:
        old_start = min(min(anchors_old), len(old_rows))
        old_end = min(max(anchors_old), len(old_rows))
    else:
        old_start = 0
        old_end = 0
    if anchors_new and new_rows:
        new_start = min(min(anchors_new), len(new_rows))
        new_end = min(max(anchors_new), len(new_rows))
    else:
        new_start = 0
        new_end = 0

    moves = tuple(
        sorted(
            changes,
            key=lambda item: (
                item.new_row_number if item.new_row_number is not None else 10**9,
                item.old_row_number if item.old_row_number is not None else 10**9,
                item.skill_name,
            ),
        )
    )
    summary = ReorderSummary(
        category=category,
        old_size=len(old_rows),
        new_size=len(new_rows),
        input_skill_count=len(batch_totals),
        resorted_element_count=len(moves),
        reorder_old_start=old_start,
        reorder_old_end=old_end,
        reorder_new_start=new_start,
        reorder_new_end=new_end,
        sequence_offset=len(new_rows) - len(old_rows),
        max_abs_row_number_delta=max(
            (abs(move.row_number_delta) for move in moves), default=0
        ),
        max_abs_rank_delta=max((abs(move.rank_delta) for move in moves), default=0),
        moves=moves,
    )
    return new_rows, summary


def rank_rows_to_dict(rows: Sequence[RankedSkill]) -> list[dict[str, object]]:
    return [row.to_dict() for row in rows]
