"""Recover row/column grids and merged cells from line projections and OCR."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .config import Config
from .geometry import BBox, interval_overlap, interval_overlap_ratio
from .models import Cell, OCRLine, Region, TableInstance
from .segmentation import LineSegment, extract_line_segments
from .text_utils import is_numeric_text, normalize_text


@dataclass
class _RowCluster:
    top: float
    bottom: float
    center: float
    lines: list[OCRLine]


class _DisjointSet:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, value: int) -> int:
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left: int, right: int) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root == right_root:
            return
        if self.rank[left_root] < self.rank[right_root]:
            left_root, right_root = right_root, left_root
        self.parent[right_root] = left_root
        if self.rank[left_root] == self.rank[right_root]:
            self.rank[left_root] += 1


def recover_tables(
    regions: Sequence[Region],
    gray: np.ndarray,
    ocr_lines: Sequence[OCRLine],
    *,
    page_id: str,
    logical_page_id: str,
    sequence: int,
    config: Config,
) -> list[TableInstance]:
    line_segments = extract_line_segments(gray, config)
    tables: list[TableInstance] = []
    for index, region in enumerate(
        (item for item in regions if item.kind == "table"), start=1
    ):
        table = _recover_one_table(
            region=region,
            line_segments=line_segments,
            ocr_lines=ocr_lines,
            page_id=page_id,
            logical_page_id=logical_page_id,
            sequence=sequence,
            table_index=index,
            config=config,
        )
        if table is not None:
            tables.append(table)
    return tables


def _recover_one_table(
    *,
    region: Region,
    line_segments: Sequence[LineSegment],
    ocr_lines: Sequence[OCRLine],
    page_id: str,
    logical_page_id: str,
    sequence: int,
    table_index: int,
    config: Config,
) -> TableInstance | None:
    bbox = region.bbox
    width, height = bbox.width, bbox.height
    if width <= 4 or height <= 4:
        return None
    horizontal = [
        segment for segment in line_segments
        if segment.orientation == "horizontal"
        and segment.length >= width * 0.11
        and interval_overlap_ratio(segment.start, segment.end, bbox.x0, bbox.x1) >= 0.20
        and bbox.y0 - 5 <= segment.pos <= bbox.y1 + 5
    ]
    vertical_all = [
        segment for segment in line_segments
        if segment.orientation == "vertical"
        and segment.length >= max(18.0, height * 0.055)
        and bbox.x0 - 5 <= segment.pos <= bbox.x1 + 5
        and interval_overlap_ratio(segment.start, segment.end, bbox.y0, bbox.y1) >= 0.10
    ]
    vertical = _filter_vertical_segments(vertical_all, bbox, config)
    local_ocr = [
        line for line in ocr_lines
        if _center_in_bbox(line.bbox, bbox, margin=2.0)
    ]

    horizontal_clusters = _cluster_segments(horizontal, "horizontal", config.boundary_merge_tolerance)
    vertical_clusters = _cluster_segments(vertical, "vertical", config.boundary_merge_tolerance)
    y_candidates = [position for position, _ in horizontal_clusters]
    x_candidates = [position for position, _ in vertical_clusters]

    x_boundaries = [bbox.x0] + [value for value in x_candidates if bbox.x0 + 3 < value < bbox.x1 - 3] + [bbox.x1]
    y_boundaries = [bbox.y0] + [value for value in y_candidates if bbox.y0 + 3 < value < bbox.y1 - 3] + [bbox.y1]
    x_boundaries = _dedupe_positions(x_boundaries, max(2.0, width * 0.006))
    y_boundaries = _dedupe_positions(y_boundaries, max(2.0, height * 0.006))

    row_clusters = _cluster_ocr_rows(local_ocr, config)
    median_text_height = _median_line_height(local_ocr)
    inferred_y, inferred_row_count = _infer_row_boundaries(
        y_boundaries,
        row_clusters,
        bbox,
        median_text_height,
        config,
    )
    inferred_x, inferred_col_count = _infer_column_boundaries(
        x_boundaries,
        row_clusters,
        bbox,
        config,
    )
    y_boundaries = _dedupe_positions(y_boundaries + inferred_y, max(2.0, height * 0.005))
    x_boundaries = _dedupe_positions(x_boundaries + inferred_x, max(2.0, width * 0.005))

    # Keep the region edges authoritative even if a faint border was detected
    # a few pixels away from the caption-anchored lattice.
    if len(x_boundaries) < 2 or len(y_boundaries) < 2:
        return None
    n_cols, n_rows = len(x_boundaries) - 1, len(y_boundaries) - 1
    if n_rows < config.min_table_rows or n_cols < config.min_table_cols:
        return None

    inferred_x_set = {round(value, 3) for value in inferred_x}
    inferred_y_set = {round(value, 3) for value in inferred_y}
    cells = _assemble_cells(
        x_boundaries=x_boundaries,
        y_boundaries=y_boundaries,
        horizontal=horizontal,
        vertical=vertical_all,
        ocr_lines=local_ocr,
        inferred_x=inferred_x_set,
        inferred_y=inferred_y_set,
        config=config,
    )
    if not cells:
        return None
    header_rows = _infer_header_rows(cells, n_rows, n_cols)
    for cell in cells:
        cell.is_header = cell.row < header_rows
    leaf_headers = _leaf_headers(cells, n_cols, header_rows)
    inferred_line_count = inferred_row_count + inferred_col_count
    structure_method = "inferred" if inferred_line_count > 0 or region.source == "ocr_caption_fallback" else "detected"
    confidence = region.confidence
    if structure_method == "inferred":
        confidence *= 0.92
    table_id = f"table_{page_id}_{table_index:03d}"
    return TableInstance(
        id=table_id,
        region_id=region.id,
        page_id=page_id,
        logical_page_id=logical_page_id,
        sequence=sequence,
        bbox=bbox,
        n_rows=n_rows,
        n_cols=n_cols,
        row_boundaries=y_boundaries,
        col_boundaries=x_boundaries,
        cells=sorted(cells, key=lambda cell: (cell.row, cell.col)),
        header_rows=header_rows,
        leaf_headers=leaf_headers,
        structure_method=structure_method,
        inferred_line_count=inferred_line_count,
        confidence=confidence,
        label=region.label,
        caption_id=region.caption_id,
        caption_text=region.caption_text,
        continued_hint=bool(region.caption_text and _continued(region.caption_text)),
        metadata={
            "inferred_x_boundaries": [round(value, 2) for value in inferred_x],
            "inferred_y_boundaries": [round(value, 2) for value in inferred_y],
            "detected_horizontal_lines": len(horizontal),
            "detected_vertical_lines": len(_cluster_segments(vertical_all, "vertical", 3.0)),
        },
    )


def _continued(text: str) -> bool:
    from .text_utils import is_continued

    return is_continued(text)


def _filter_vertical_segments(
    segments: Sequence[LineSegment], bbox: BBox, config: Config
) -> list[LineSegment]:
    groups: list[list[LineSegment]] = []
    for segment in sorted(segments, key=lambda item: item.pos):
        if groups and abs(segment.pos - groups[-1][-1].pos) <= config.boundary_merge_tolerance:
            groups[-1].append(segment)
        else:
            groups.append([segment])
    result: list[LineSegment] = []
    for group in groups:
        pos = float(np.mean([item.pos for item in group]))
        is_outer = abs(pos - bbox.x0) <= 7 or abs(pos - bbox.x1) <= 7
        total_coverage = _coverage(group, bbox.y0, bbox.y1, tolerance=4.0)
        if is_outer or len(group) >= 2 or total_coverage >= bbox.height * 0.38:
            result.extend(group)
    return result


def _cluster_segments(
    segments: Sequence[LineSegment],
    orientation: str,
    tolerance: float,
) -> list[tuple[float, list[LineSegment]]]:
    matching = [segment for segment in segments if segment.orientation == orientation]
    clusters: list[tuple[float, list[LineSegment]]] = []
    for segment in sorted(matching, key=lambda item: item.pos):
        if clusters and abs(segment.pos - clusters[-1][0]) <= tolerance:
            pos, members = clusters[-1]
            members.append(segment)
            clusters[-1] = (float(np.mean([item.pos for item in members])), members)
        else:
            clusters.append((segment.pos, [segment]))
    return clusters


def _dedupe_positions(values: Iterable[float], tolerance: float) -> list[float]:
    result: list[float] = []
    for value in sorted(float(item) for item in values):
        if result and abs(value - result[-1]) <= tolerance:
            result[-1] = (result[-1] + value) / 2.0
        else:
            result.append(value)
    return result


def _cluster_ocr_rows(lines: Sequence[OCRLine], config: Config) -> list[_RowCluster]:
    if not lines:
        return []
    median_height = _median_line_height(lines)
    tolerance = max(5.0, median_height * config.ocr_row_tolerance_ratio)
    ordered = sorted(lines, key=lambda line: line.bbox.center[1])
    clusters: list[_RowCluster] = []
    for line in ordered:
        center = line.bbox.center[1]
        target: _RowCluster | None = None
        for cluster in reversed(clusters):
            if abs(center - cluster.center) <= tolerance:
                target = cluster
                break
            overlap = interval_overlap(line.bbox.y0, line.bbox.y1, cluster.top, cluster.bottom)
            if overlap / max(1.0, min(line.bbox.height, cluster.bottom - cluster.top)) >= 0.42:
                target = cluster
                break
        if target is None:
            clusters.append(
                _RowCluster(top=line.bbox.y0, bottom=line.bbox.y1, center=center, lines=[line])
            )
        else:
            target.lines.append(line)
            target.top = min(target.top, line.bbox.y0)
            target.bottom = max(target.bottom, line.bbox.y1)
            target.center = float(np.mean([item.bbox.center[1] for item in target.lines]))
    return sorted(clusters, key=lambda cluster: cluster.center)


def _median_line_height(lines: Sequence[OCRLine]) -> float:
    heights = [line.bbox.height for line in lines if line.bbox.height > 0]
    return float(np.median(heights)) if heights else 16.0


def _infer_row_boundaries(
    existing: Sequence[float],
    row_clusters: Sequence[_RowCluster],
    bbox: BBox,
    median_text_height: float,
    config: Config,
) -> tuple[list[float], int]:
    additions: list[float] = []
    tolerance = max(10.0, median_text_height * 1.10)
    for previous, current in zip(row_clusters, row_clusters[1:]):
        gap = current.top - previous.bottom
        if gap < 2:
            continue
        candidate = (previous.bottom + current.top) / 2.0
        if not (bbox.y0 + 3 < candidate < bbox.y1 - 3):
            continue
        if min(abs(candidate - value) for value in list(existing) + additions) <= tolerance:
            continue
        additions.append(candidate)
    return additions, len(additions)


def _infer_column_boundaries(
    existing: Sequence[float],
    row_clusters: Sequence[_RowCluster],
    bbox: BBox,
    config: Config,
) -> tuple[list[float], int]:
    gap_votes: list[float] = []
    multi_cell_rows = 0
    for row in row_clusters:
        if len(row.lines) < 2:
            continue
        ordered = sorted(row.lines, key=lambda line: line.bbox.x0)
        row_has_gap = False
        for left, right in zip(ordered, ordered[1:]):
            gap = right.bbox.x0 - left.bbox.x1
            if gap <= 4:
                continue
            candidate = (left.bbox.x1 + right.bbox.x0) / 2.0
            if bbox.x0 + 3 < candidate < bbox.x1 - 3:
                gap_votes.append(candidate)
                row_has_gap = True
        if row_has_gap:
            multi_cell_rows += 1
    if not gap_votes:
        return [], 0
    tolerance = max(7.0, bbox.width * 0.018)
    clusters: list[list[float]] = []
    for value in sorted(gap_votes):
        if clusters and abs(value - np.mean(clusters[-1])) <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    required_support = 2 if multi_cell_rows >= 3 else 1
    additions: list[float] = []
    boundary_tolerance = max(10.0, bbox.width * 0.035)
    for cluster in clusters:
        if len(cluster) < required_support:
            continue
        candidate = float(np.mean(cluster))
        if min(abs(candidate - value) for value in list(existing) + additions) <= boundary_tolerance:
            continue
        additions.append(candidate)
    return additions, len(additions)


def _coverage(
    segments: Sequence[LineSegment],
    start: float,
    end: float,
    *,
    tolerance: float,
) -> float:
    del tolerance
    intervals = sorted(
        (max(start, segment.start), min(end, segment.end))
        for segment in segments
        if segment.end > start and segment.start < end
    )
    if not intervals:
        return 0.0
    merged: list[list[float]] = []
    for left, right in intervals:
        if right <= left:
            continue
        if merged and left <= merged[-1][1] + 2.0:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return sum(right - left for left, right in merged)


def _edge_present(
    segments: Sequence[LineSegment],
    position: float,
    start: float,
    end: float,
    *,
    inferred_positions: set[float],
    tolerance: float,
    min_ratio: float = 0.52,
) -> bool:
    if round(position, 3) in inferred_positions:
        return True
    local = [segment for segment in segments if abs(segment.pos - position) <= tolerance]
    coverage = _coverage(local, start, end, tolerance=tolerance)
    return coverage >= max(2.0, (end - start) * min_ratio)


def _assemble_cells(
    *,
    x_boundaries: Sequence[float],
    y_boundaries: Sequence[float],
    horizontal: Sequence[LineSegment],
    vertical: Sequence[LineSegment],
    ocr_lines: Sequence[OCRLine],
    inferred_x: set[float],
    inferred_y: set[float],
    config: Config,
) -> list[Cell]:
    n_cols, n_rows = len(x_boundaries) - 1, len(y_boundaries) - 1
    disjoint = _DisjointSet(n_rows * n_cols)

    def index(row: int, col: int) -> int:
        return row * n_cols + col

    for row in range(n_rows):
        y0, y1 = y_boundaries[row], y_boundaries[row + 1]
        for col in range(n_cols):
            if col + 1 < n_cols:
                edge_x = x_boundaries[col + 1]
                if not _edge_present(
                    vertical,
                    edge_x,
                    y0,
                    y1,
                    inferred_positions=inferred_x,
                    tolerance=max(3.0, config.boundary_merge_tolerance + 0.7),
                ):
                    disjoint.union(index(row, col), index(row, col + 1))
            if row + 1 < n_rows:
                edge_y = y_boundaries[row + 1]
                x0, x1 = x_boundaries[col], x_boundaries[col + 1]
                if not _edge_present(
                    horizontal,
                    edge_y,
                    x0,
                    x1,
                    inferred_positions=inferred_y,
                    tolerance=max(3.0, config.boundary_merge_tolerance + 0.7),
                ):
                    disjoint.union(index(row, col), index(row + 1, col))

    members: dict[int, list[tuple[int, int]]] = {}
    for row in range(n_rows):
        for col in range(n_cols):
            members.setdefault(disjoint.find(index(row, col)), []).append((row, col))

    cells: list[Cell] = []
    used_lines: set[int] = set()
    for component in members.values():
        row = min(item[0] for item in component)
        col = min(item[1] for item in component)
        row_end = max(item[0] for item in component) + 1
        col_end = max(item[1] for item in component) + 1
        bbox = BBox(
            x_boundaries[col],
            y_boundaries[row],
            x_boundaries[col_end],
            y_boundaries[row_end],
        )
        text_lines: list[OCRLine] = []
        for line in ocr_lines:
            center_x, center_y = line.bbox.center
            if bbox.x0 - 1 <= center_x <= bbox.x1 + 1 and bbox.y0 - 1 <= center_y <= bbox.y1 + 1:
                text_lines.append(line)
                used_lines.add(id(line))
        text_lines.sort(key=lambda line: (line.bbox.y0, line.bbox.x0))
        text = " ".join(line.text for line in text_lines).strip()
        confidence = 0.76
        if text:
            confidence += 0.08
        if row_end - row > 1 or col_end - col > 1:
            confidence += 0.05
        cells.append(
            Cell(
                row=row,
                col=col,
                rowspan=row_end - row,
                colspan=col_end - col,
                bbox=bbox,
                text=text,
                confidence=min(0.98, confidence),
            )
        )
    return cells


def _infer_header_rows(cells: Sequence[Cell], n_rows: int, n_cols: int) -> int:
    by_row: dict[int, list[Cell]] = {}
    for cell in cells:
        by_row.setdefault(cell.row, []).append(cell)
    first_numeric_row: int | None = None
    for row in range(n_rows):
        row_cells = by_row.get(row, [])
        nonempty = [cell for cell in row_cells if cell.text.strip()]
        numeric = [cell for cell in nonempty if is_numeric_text(cell.text)]
        if nonempty and len(numeric) >= max(1, int(np.ceil(len(nonempty) * 0.30))):
            first_numeric_row = row
            break
    if first_numeric_row is not None:
        return max(1, min(first_numeric_row, 4, n_rows - 1))

    header_keywords = {
        "model", "method", "dataset", "category", "name", "value", "score", "accuracy",
        "precision", "recall", "f1", "params", "latency", "metric", "samples", "split",
        "type", "size", "result", "results", "group", "setting",
    }
    candidate = 0
    for row in range(min(4, n_rows - 1)):
        row_cells = by_row.get(row, [])
        if not row_cells:
            break
        all_merged_title = len(row_cells) == 1 and row_cells[0].colspan == n_cols
        has_group_span = any(cell.colspan > 1 for cell in row_cells)
        tokens = set(normalize_text(" ".join(cell.text for cell in row_cells)).split())
        keyword_hits = len(tokens & header_keywords)
        if all_merged_title or has_group_span or keyword_hits >= 2:
            candidate = row + 1
        else:
            break
    return max(1, candidate) if n_rows > 1 else 0


def _leaf_headers(cells: Sequence[Cell], n_cols: int, header_rows: int) -> list[str]:
    if header_rows <= 0:
        return [""] * n_cols
    leaf_row = header_rows - 1
    values = [""] * n_cols
    for cell in cells:
        if cell.row <= leaf_row < cell.row_end:
            for col in range(cell.col, cell.col_end):
                if 0 <= col < n_cols:
                    values[col] = cell.text
    return values


def _center_in_bbox(box: BBox, container: BBox, *, margin: float = 0.0) -> bool:
    center_x, center_y = box.center
    return (
        container.x0 - margin <= center_x <= container.x1 + margin
        and container.y0 - margin <= center_y <= container.y1 + margin
    )

