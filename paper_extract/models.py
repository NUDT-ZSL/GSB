"""Pipeline data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .geometry import BBox


@dataclass
class DocumentSpec:
    sample_id: str
    page_id: str
    logical_page_id: str
    sequence: int
    quality: str
    image_path: Path
    ocr_path: Path | None
    captions_path: Path | None
    captions_inline: list[dict[str, Any]] | None
    ocr_inline: list[dict[str, Any]] | dict[str, Any] | None
    paper_id: str
    manifest_dir: Path


@dataclass
class OCRLine:
    id: str
    text: str
    bbox: BBox
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "bbox": self.bbox.as_list(2),
            "confidence": round(self.confidence, 4),
        }


@dataclass
class CaptionCandidate:
    id: str
    kind: str
    text: str
    bbox: BBox
    confidence: float = 1.0
    label: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "text": self.text,
            "bbox": self.bbox.as_list(2),
            "confidence": round(self.confidence, 4),
        }


@dataclass
class Region:
    id: str
    kind: str
    bbox: BBox
    confidence: float
    source: str
    page_id: str
    logical_page_id: str
    sequence: int
    caption_id: str | None = None
    caption_text: str | None = None
    label: str | None = None
    caption_match: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = {
            "id": self.id,
            "kind": self.kind,
            "bbox": self.bbox.as_list(2),
            "confidence": round(float(self.confidence), 4),
            "source": self.source,
            "page_id": self.page_id,
            "logical_page_id": self.logical_page_id,
            "sequence": self.sequence,
            "label": self.label,
            "caption_id": self.caption_id,
            "caption_text": self.caption_text,
            "caption_match": self.caption_match,
        }
        result.update(self.metadata)
        return result


@dataclass
class Cell:
    row: int
    col: int
    rowspan: int
    colspan: int
    bbox: BBox
    text: str
    confidence: float = 0.0
    is_header: bool = False

    @property
    def row_end(self) -> int:
        return self.row + self.rowspan

    @property
    def col_end(self) -> int:
        return self.col + self.colspan

    def signature(self) -> tuple[int, int, int, int]:
        return self.row, self.col, self.rowspan, self.colspan

    def to_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "col": self.col,
            "rowspan": self.rowspan,
            "colspan": self.colspan,
            "bbox": self.bbox.as_list(2),
            "text": self.text,
            "confidence": round(float(self.confidence), 4),
            "is_header": self.is_header,
        }


@dataclass
class TableInstance:
    id: str
    region_id: str
    page_id: str
    logical_page_id: str
    sequence: int
    bbox: BBox
    n_rows: int
    n_cols: int
    row_boundaries: list[float]
    col_boundaries: list[float]
    cells: list[Cell]
    header_rows: int
    leaf_headers: list[str]
    structure_method: str
    inferred_line_count: int
    confidence: float
    label: str | None = None
    caption_id: str | None = None
    caption_text: str | None = None
    continued_hint: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def data_start_row(self) -> int:
        return min(max(self.header_rows, 0), self.n_rows)

    @property
    def column_widths(self) -> list[float]:
        total = self.col_boundaries[-1] - self.col_boundaries[0]
        if total <= 0:
            return []
        return [
            (self.col_boundaries[index + 1] - self.col_boundaries[index]) / total
            for index in range(self.n_cols)
        ]

    def header_cells(self) -> list[Cell]:
        return [cell for cell in self.cells if cell.row < self.header_rows]

    def data_cells(self) -> list[Cell]:
        return [cell for cell in self.cells if cell.row >= self.header_rows]

    def structure_signature(self) -> tuple[Any, ...]:
        spans = tuple(sorted(cell.signature() for cell in self.cells))
        return self.n_rows, self.n_cols, spans

    def to_dict(self, *, include_cells: bool = True) -> dict[str, Any]:
        result = {
            "id": self.id,
            "region_id": self.region_id,
            "page_id": self.page_id,
            "logical_page_id": self.logical_page_id,
            "sequence": self.sequence,
            "label": self.label,
            "caption_id": self.caption_id,
            "caption_text": self.caption_text,
            "continued_hint": self.continued_hint,
            "bbox": self.bbox.as_list(2),
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "row_boundaries": [round(value, 2) for value in self.row_boundaries],
            "col_boundaries": [round(value, 2) for value in self.col_boundaries],
            "header_rows": self.header_rows,
            "leaf_headers": self.leaf_headers,
            "structure_method": self.structure_method,
            "inferred_line_count": self.inferred_line_count,
            "confidence": round(float(self.confidence), 4),
        }
        if include_cells:
            result["cells"] = [cell.to_dict() for cell in self.cells]
        result.update(self.metadata)
        return result


@dataclass
class PageResult:
    spec: DocumentSpec
    width: int
    height: int
    regions: list[Region]
    tables: list[TableInstance]
    ocr_lines: list[OCRLine]
    captions: list[CaptionCandidate]
    filtered_candidates: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_region_document(self) -> dict[str, Any]:
        return {
            "sample_id": self.spec.sample_id,
            "page_id": self.spec.page_id,
            "logical_page_id": self.spec.logical_page_id,
            "sequence": self.spec.sequence,
            "quality": self.spec.quality,
            "paper_id": self.spec.paper_id,
            "image": str(self.spec.image_path),
            "width": self.width,
            "height": self.height,
            "regions": [region.to_dict() for region in self.regions],
            "filtered_candidates": self.filtered_candidates,
            "warnings": self.warnings,
        }

    def to_cell_document(self) -> dict[str, Any]:
        return {
            "sample_id": self.spec.sample_id,
            "page_id": self.spec.page_id,
            "logical_page_id": self.spec.logical_page_id,
            "sequence": self.spec.sequence,
            "quality": self.spec.quality,
            "paper_id": self.spec.paper_id,
            "image": str(self.spec.image_path),
            "width": self.width,
            "height": self.height,
            "tables": [table.to_dict() for table in self.tables],
        }


@dataclass
class ContinuationDecision:
    source_table_id: str
    target_table_id: str
    from_page_id: str
    to_page_id: str
    source_label: str | None
    target_label: str | None
    column_count_match: bool
    header_similarity: float
    width_similarity: float
    label_match: bool
    accepted: bool
    score: float
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_table_id": self.source_table_id,
            "target_table_id": self.target_table_id,
            "from_page_id": self.from_page_id,
            "to_page_id": self.to_page_id,
            "source_label": self.source_label,
            "target_label": self.target_label,
            "column_count_match": self.column_count_match,
            "header_similarity": round(float(self.header_similarity), 4),
            "width_similarity": round(float(self.width_similarity), 4),
            "label_match": self.label_match,
            "accepted": self.accepted,
            "score": round(float(self.score), 4),
            "reasons": list(self.reasons),
        }


@dataclass
class LogicalTable:
    id: str
    label: str | None
    n_cols: int
    header_rows: int
    header_cells: list[dict[str, Any]]
    header: list[list[Any]]
    leaf_headers: list[str]
    data: list[list[Any]]
    cells: list[dict[str, Any]]
    segments: list[dict[str, Any]]
    page_ids: list[str]
    confidence: float
    merged_data_cells: list[dict[str, Any]] = field(default_factory=list)

    @property
    def n_data_rows(self) -> int:
        return len(self.data)

    @property
    def n_rows(self) -> int:
        return self.header_rows + len(self.data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "n_cols": self.n_cols,
            "n_rows": self.n_rows,
            "header_rows": self.header_rows,
            "n_header_rows": self.header_rows,
            "n_data_rows": self.n_data_rows,
            "leaf_headers": self.leaf_headers,
            "header": self.header,
            "header_cells": self.header_cells,
            "data": self.data,
            "cells": self.cells,
            "merged_data_cells": self.merged_data_cells,
            "segments": self.segments,
            "page_ids": self.page_ids,
            "confidence": round(float(self.confidence), 4),
        }


@dataclass
class PaperResult:
    paper_id: str
    logical_tables: list[LogicalTable]
    continuation_decisions: list[ContinuationDecision]

    def to_dict(self) -> dict[str, Any]:
        return {
            "paper_id": self.paper_id,
            "logical_tables": [table.to_dict() for table in self.logical_tables],
            "continuation_decisions": [decision.to_dict() for decision in self.continuation_decisions],
        }
