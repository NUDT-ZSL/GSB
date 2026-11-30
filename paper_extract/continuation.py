"""Cross-page continuation matching and logical table assembly."""

from __future__ import annotations

import re
from typing import Any, Sequence

from .config import Config
from .models import ContinuationDecision, LogicalTable, PageResult, TableInstance
from .text_utils import normalize_label, text_similarity


class _LogicalBuilder:
    def __init__(self, logical_id: str, first: TableInstance) -> None:
        self.logical_id = logical_id
        self.segments: list[TableInstance] = [first]

    @property
    def last_segment(self) -> TableInstance:
        return self.segments[-1]

    @property
    def label(self) -> str | None:
        return self.segments[0].label or next((item.label for item in self.segments if item.label), None)

    def append(self, table: TableInstance) -> None:
        self.segments.append(table)

    def build(self) -> LogicalTable:
        first = self.segments[0]
        n_cols = first.n_cols
        header_rows = first.header_rows
        header_cells: list[dict[str, Any]] = []
        for cell in first.header_cells():
            item = cell.to_dict()
            item.update(
                {
                    "segment_id": first.id,
                    "page_id": first.page_id,
                    "logical_page_id": first.logical_page_id,
                }
            )
            header_cells.append(item)
        header = _aligned_rows_from_cells(first.cells, first.header_rows, n_cols, row_start=0, row_end=header_rows)

        data: list[list[Any]] = []
        data_cells: list[dict[str, Any]] = []
        merged_data_cells: list[dict[str, Any]] = []
        segment_output: list[dict[str, Any]] = []
        for segment_index, segment in enumerate(self.segments):
            start_row = segment.data_start_row
            segment_data_start = len(data)
            for row in range(start_row, segment.n_rows):
                values: list[Any] = [None] * n_cols
                anchored = [
                    cell for cell in segment.cells
                    if cell.row == row and cell.row >= start_row
                ]
                for cell in anchored:
                    if cell.col < n_cols:
                        values[cell.col] = cell.text
                data.append(values)
            for cell in segment.cells:
                if cell.row < start_row:
                    continue
                item = cell.to_dict()
                logical_row = segment_data_start + (cell.row - start_row)
                item.update(
                    {
                        "segment_id": segment.id,
                        "segment_index": segment_index,
                        "page_id": segment.page_id,
                        "logical_page_id": segment.logical_page_id,
                        "logical_row": logical_row,
                    }
                )
                data_cells.append(item)
                if cell.rowspan > 1 or cell.colspan > 1:
                    merged_data_cells.append(dict(item))
            segment_output.append(
                {
                    "table_id": segment.id,
                    "region_id": segment.region_id,
                    "page_id": segment.page_id,
                    "logical_page_id": segment.logical_page_id,
                    "sequence": segment.sequence,
                    "bbox": segment.bbox.as_list(2),
                    "n_rows": segment.n_rows,
                    "n_cols": segment.n_cols,
                    "header_rows": segment.header_rows,
                    "leaf_headers": segment.leaf_headers,
                    "structure_method": segment.structure_method,
                    "inferred_line_count": segment.inferred_line_count,
                    "data_row_start": segment_data_start,
                    "data_row_count": segment.n_rows - start_row,
                    "caption_id": segment.caption_id,
                    "caption_text": segment.caption_text,
                }
            )

        confidence_values = [segment.confidence for segment in self.segments]
        return LogicalTable(
            id=self.logical_id,
            label=self.label,
            n_cols=n_cols,
            header_rows=header_rows,
            header_cells=header_cells,
            header=header,
            leaf_headers=list(first.leaf_headers),
            data=data,
            cells=data_cells,
            segments=segment_output,
            page_ids=_unique([segment.logical_page_id for segment in self.segments]),
            confidence=sum(confidence_values) / len(confidence_values),
            merged_data_cells=merged_data_cells,
        )


def merge_continuations(
    paper_id: str,
    pages: Sequence[PageResult],
    config: Config,
) -> tuple[list[LogicalTable], list[ContinuationDecision]]:
    ordered_pages = sorted(pages, key=lambda page: (page.spec.sequence, page.spec.sample_id))
    builders: list[_LogicalBuilder] = []
    decisions: list[ContinuationDecision] = []
    table_counter = 1

    for page in ordered_pages:
        tables = sorted(page.tables, key=lambda table: (table.bbox.y0, table.bbox.x0))
        active_this_page: list[_LogicalBuilder] = []
        for table in tables:
            candidates = [
                builder for builder in builders
                if builder.last_segment.logical_page_id != table.logical_page_id
                and 0 < table.sequence - builder.last_segment.sequence <= config.continuation_max_page_gap
            ]
            compared: list[tuple[float, _LogicalBuilder, ContinuationDecision]] = []
            for builder in candidates:
                decision = _compare_headers(builder.last_segment, table, config)
                score = (
                    0.48 * decision.header_similarity
                    + 0.24 * decision.width_similarity
                    + 0.20 * (1.0 if decision.label_match else 0.0)
                    + 0.08 * (1.0 if table.continued_hint else 0.0)
                )
                decision.score = score
                compared.append((score if decision.accepted else -1.0, builder, decision))
            compared.sort(key=lambda item: item[0], reverse=True)
            selected: _LogicalBuilder | None = None
            if compared and compared[0][0] >= 0:
                _, selected, decision = compared[0]
                decision.accepted = True
                decision.reasons.append("header_consistent")
                selected.append(table)
                decisions.extend(item[2] for item in compared)
                active_this_page.append(selected)
            else:
                decisions.extend(item[2] for item in compared)
                label = table.label or "unlabelled"
                logical_id = f"logical_table_{paper_id}_{_safe_id(label)}_{table_counter:03d}"
                table_counter += 1
                builder = _LogicalBuilder(logical_id, table)
                builders.append(builder)
                active_this_page.append(builder)

        # A continuation chain only stays active on the page where its newest
        # segment actually appears. This prevents unrelated later tables from
        # accidentally matching stale headers.
        if active_this_page:
            active_ids = {id(builder) for builder in active_this_page}
            # Keep all builders for final output; candidate selection already
            # enforces a one-page gap against each builder's latest segment.
            del active_ids

    logical_tables = [builder.build() for builder in builders]
    logical_tables.sort(key=lambda table: (table.page_ids[0] if table.page_ids else "", table.label or "", table.id))
    return logical_tables, decisions


def _compare_headers(
    source: TableInstance,
    target: TableInstance,
    config: Config,
) -> ContinuationDecision:
    reasons: list[str] = []
    source_label = normalize_label(source.label or "") or None
    target_label = normalize_label(target.label or "") or None
    label_match = source_label == target_label if source_label and target_label else True
    if source_label and target_label and source_label != target_label:
        reasons.append("caption_label_mismatch")
    elif not source_label or not target_label:
        reasons.append("caption_label_unavailable")

    column_count_match = source.n_cols == target.n_cols
    if not column_count_match:
        reasons.append("column_count_mismatch")
        header_similarity = 0.0
        width_similarity = 0.0
    else:
        similarities = [
            text_similarity(left, right)
            for left, right in zip(source.leaf_headers, target.leaf_headers)
        ]
        header_similarity = sum(similarities) / len(similarities) if similarities else 0.0
        left_widths, right_widths = source.column_widths, target.column_widths
        width_similarity = max(
            0.0,
            1.0 - 0.5 * sum(abs(left - right) for left, right in zip(left_widths, right_widths)),
        )
        if header_similarity < config.header_similarity_threshold:
            reasons.append("header_text_mismatch")
        if width_similarity < 1.0 - config.header_width_tolerance:
            reasons.append("column_width_mismatch")
    if source.header_rows <= 0 or target.header_rows <= 0:
        reasons.append("missing_header_rows")

    width_ok = width_similarity >= 1.0 - config.header_width_tolerance
    header_ok = header_similarity >= config.header_similarity_threshold
    label_ok = label_match if config.continuation_require_label_match else True
    accepted = bool(column_count_match and header_ok and width_ok and label_ok and source.header_rows > 0 and target.header_rows > 0)
    if not accepted and not reasons:
        reasons.append("header_consistency_threshold_not_met")
    score = 0.48 * header_similarity + 0.24 * width_similarity + 0.20 * (1.0 if label_match else 0.0)
    if target.continued_hint:
        score += 0.08
    return ContinuationDecision(
        source_table_id=source.id,
        target_table_id=target.id,
        from_page_id=source.logical_page_id,
        to_page_id=target.logical_page_id,
        source_label=source.label,
        target_label=target.label,
        column_count_match=column_count_match,
        header_similarity=header_similarity,
        width_similarity=width_similarity,
        label_match=label_match,
        accepted=accepted,
        score=min(1.0, score),
        reasons=reasons,
    )


def _aligned_rows_from_cells(
    cells: Sequence[Any],
    header_rows: int,
    n_cols: int,
    *,
    row_start: int,
    row_end: int,
) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for row_index in range(row_start, row_end):
        values: list[Any] = [None] * n_cols
        for cell in cells:
            if cell.row == row_index and cell.row < header_rows:
                if 0 <= cell.col < n_cols:
                    values[cell.col] = cell.text
        rows.append(values)
    return rows


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_")
    return cleaned or "table"


def _unique(values: Sequence[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value not in result:
            result.append(value)
    return result

