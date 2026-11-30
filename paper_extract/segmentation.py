"""Image/OCR region detection for ruled tables and figures."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .config import Config
from .geometry import BBox, interval_overlap_ratio, iou, overlap_ratio
from .models import CaptionCandidate, OCRLine, Region


@dataclass(frozen=True)
class LineSegment:
    orientation: str
    pos: float
    start: float
    end: float

    @property
    def length(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class GridCandidate:
    bbox: BBox
    confidence: float
    horizontal_lines: list[LineSegment]
    vertical_lines: list[LineSegment]


@dataclass
class _RunGroup:
    orientation: str
    pos_min: float
    pos_max: float
    start: float
    end: float
    weighted_pos: float
    weight: float


def build_binary(gray: np.ndarray, threshold: int) -> np.ndarray:
    return np.asarray(gray) < int(threshold)


def _runs(indices: np.ndarray, max_gap: int, min_length: int) -> Iterable[tuple[int, int]]:
    if indices.size == 0:
        return
    start = previous = int(indices[0])
    for raw_index in indices[1:]:
        index = int(raw_index)
        if index - previous > max_gap + 1:
            if previous - start + 1 >= min_length:
                yield start, previous + 1
            start = index
        previous = index
    if previous - start + 1 >= min_length:
        yield start, previous + 1


def extract_line_segments(gray: np.ndarray, config: Config) -> list[LineSegment]:
    binary = build_binary(gray, config.line_dark_threshold)
    height, width = binary.shape
    horizontal_min = max(4, int(round(width * config.horizontal_min_length_ratio)))
    vertical_min = max(4, int(config.vertical_min_length_px))
    groups: list[_RunGroup] = []

    def add_run(orientation: str, pos: int, start: int, end: int) -> None:
        length = end - start
        candidates = []
        for group in groups:
            if group.orientation != orientation:
                continue
            if pos < group.pos_min - 2 or pos > group.pos_max + 2:
                continue
            overlap = interval_overlap_ratio(start, end, group.start, group.end)
            if overlap >= 0.35:
                candidates.append((overlap, group))
        if candidates:
            group = max(candidates, key=lambda item: item[0])[1]
            group.pos_min = min(group.pos_min, float(pos))
            group.pos_max = max(group.pos_max, float(pos))
            group.start = min(group.start, float(start))
            group.end = max(group.end, float(end))
            group.weighted_pos += float(pos) * length
            group.weight += float(length)
        else:
            groups.append(
                _RunGroup(
                    orientation=orientation,
                    pos_min=float(pos),
                    pos_max=float(pos),
                    start=float(start),
                    end=float(end),
                    weighted_pos=float(pos) * length,
                    weight=float(length),
                )
            )

    for y in range(height):
        for start, end in _runs(np.flatnonzero(binary[y]), config.line_gap_close, horizontal_min):
            add_run("horizontal", y, start, end)
    for x in range(width):
        for start, end in _runs(np.flatnonzero(binary[:, x]), config.line_gap_close, vertical_min):
            add_run("vertical", x, start, end)

    segments: list[LineSegment] = []
    for group in groups:
        pos = group.weighted_pos / group.weight if group.weight else (group.pos_min + group.pos_max) / 2.0
        # A one-pixel anti-aliased fringe is not a separate line.
        if group.end - group.start < max(3, (horizontal_min if group.orientation == "horizontal" else vertical_min) * 0.7):
            continue
        segments.append(
            LineSegment(
                orientation=group.orientation,
                pos=pos,
                start=group.start,
                end=group.end,
            )
        )
    return segments


def _x_overlap_ratio(a: LineSegment, b: LineSegment) -> float:
    return interval_overlap_ratio(a.start, a.end, b.start, b.end)


def _caption_barrier(
    previous_y: float,
    current_y: float,
    x0: float,
    x1: float,
    captions: Sequence[CaptionCandidate],
) -> bool:
    for caption in captions:
        if caption.kind != "table":
            continue
        if caption.raw.get("derived"):
            continue
        center_y = (caption.bbox.y0 + caption.bbox.y1) / 2.0
        if previous_y + 3 < center_y < current_y - 3:
            if interval_overlap_ratio(x0, x1, caption.bbox.x0, caption.bbox.x1) > 0.2:
                return True
    return False


def _cluster_horizontal_lines(
    horizontal: Sequence[LineSegment],
    vertical: Sequence[LineSegment],
    page_width: int,
    page_height: int,
    config: Config,
    captions: Sequence[CaptionCandidate],
) -> list[GridCandidate]:
    minimum_horizontal = max(4, int(round(page_width * config.horizontal_min_length_ratio)))
    candidates: list[GridCandidate] = []
    groups: list[list[LineSegment]] = []
    sorted_lines = sorted(horizontal, key=lambda line: line.pos)
    for line in sorted_lines:
        if line.length < minimum_horizontal:
            continue
        best_group: list[LineSegment] | None = None
        best_score = 0.0
        for group in groups:
            last = group[-1]
            gap = line.pos - last.pos
            if gap <= 0 or gap > config.table_cluster_y_gap:
                continue
            overlap = _x_overlap_ratio(line, last)
            group_x0 = min(item.start for item in group)
            group_x1 = max(item.end for item in group)
            overlap_all = interval_overlap_ratio(line.start, line.end, group_x0, group_x1)
            if overlap < 0.35 or overlap_all < 0.35:
                continue
            if _caption_barrier(last.pos, line.pos, group_x0, group_x1, captions):
                continue
            score = overlap_all + min(1.0, gap / max(20.0, config.table_cluster_y_gap))
            if score > best_score:
                best_score = score
                best_group = group
        if best_group is None:
            groups.append([line])
        else:
            best_group.append(line)

    for group in groups:
        if len(group) < config.table_min_horizontal_lines:
            continue
        x0 = min(line.start for line in group)
        x1 = max(line.end for line in group)
        y0 = min(line.pos for line in group)
        y1 = max(line.pos for line in group)
        grid_height = max(1.0, y1 - y0)
        vertical_inside = [
            line for line in vertical
            if x0 - 4 <= line.pos <= x1 + 4
            and interval_overlap_ratio(line.start, line.end, y0, y1) >= 0.25
            and line.length >= max(config.vertical_min_length_px, grid_height * 0.045)
        ]
        distinct_x = _cluster_positions([line.pos for line in vertical_inside], tolerance=3.0)
        if len(distinct_x) < config.table_min_vertical_lines:
            continue
        bbox = BBox(x0, y0, x1, y1).clip(page_width, page_height)
        if bbox.width < 20 or bbox.height < 20:
            continue
        regularity = _line_regularity([line.pos for line in group])
        confidence = min(
            0.98,
            0.48
            + min(0.24, len(group) * 0.025)
            + min(0.16, len(distinct_x) * 0.018)
            + 0.10 * regularity,
        )
        candidates.append(
            GridCandidate(
                bbox=bbox,
                confidence=confidence,
                horizontal_lines=list(group),
                vertical_lines=vertical_inside,
            )
        )
    return _merge_grid_candidates(candidates, config.region_duplicate_iou)


def _line_regularity(positions: Sequence[float]) -> float:
    if len(positions) < 3:
        return 0.0
    diffs = np.diff(np.array(sorted(positions), dtype=float))
    diffs = diffs[diffs > 0]
    if diffs.size == 0:
        return 0.0
    median = float(np.median(diffs))
    if median <= 0:
        return 0.0
    spread = float(np.median(np.abs(diffs - median))) / median
    return max(0.0, 1.0 - min(1.0, spread))


def _merge_grid_candidates(candidates: Sequence[GridCandidate], duplicate_iou: float) -> list[GridCandidate]:
    ordered = sorted(candidates, key=lambda item: (item.bbox.y0, item.bbox.x0))
    merged: list[GridCandidate] = []
    for candidate in ordered:
        match_index = None
        for index, current in enumerate(merged):
            if iou(candidate.bbox, current.bbox) >= duplicate_iou:
                match_index = index
                break
            if (
                overlap_ratio(candidate.bbox, current.bbox) > 0.72
                and abs(candidate.bbox.y0 - current.bbox.y0) < 8
                and abs(candidate.bbox.y1 - current.bbox.y1) < 8
            ):
                match_index = index
                break
        if match_index is None:
            merged.append(candidate)
        else:
            current = merged[match_index]
            current.bbox = current.bbox.union(candidate.bbox)
            current.confidence = max(current.confidence, candidate.confidence)
            current.horizontal_lines = _dedupe_lines(current.horizontal_lines + candidate.horizontal_lines)
            current.vertical_lines = _dedupe_lines(current.vertical_lines + candidate.vertical_lines)
    return merged


def _dedupe_lines(lines: Sequence[LineSegment]) -> list[LineSegment]:
    result: list[LineSegment] = []
    for line in sorted(lines, key=lambda item: (item.pos, item.start)):
        if any(
            existing.orientation == line.orientation
            and abs(existing.pos - line.pos) < 2.0
            and interval_overlap_ratio(existing.start, existing.end, line.start, line.end) > 0.8
            for existing in result
        ):
            continue
        result.append(line)
    return result


def _cluster_positions(values: Sequence[float], tolerance: float) -> list[float]:
    if not values:
        return []
    clusters: list[list[float]] = []
    for value in sorted(values):
        if clusters and abs(value - clusters[-1][-1]) <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [float(np.mean(cluster)) for cluster in clusters]


def _area_aspect_reason(
    bbox: BBox,
    page_width: int,
    page_height: int,
    kind: str,
    config: Config,
) -> str | None:
    page_area = float(page_width * page_height)
    area_ratio = bbox.area / page_area if page_area else 0.0
    if kind == "table":
        if area_ratio < config.table_min_area_ratio:
            return "area_below_table_minimum"
        if area_ratio > config.table_max_area_ratio:
            return "area_above_table_maximum"
    else:
        if area_ratio < config.figure_min_area_ratio:
            return "area_below_figure_minimum"
        if area_ratio > config.figure_max_area_ratio:
            return "area_above_figure_maximum"
    if bbox.aspect_ratio < config.region_min_aspect_ratio:
        return "aspect_too_narrow"
    if bbox.aspect_ratio > config.region_max_aspect_ratio:
        return "aspect_too_wide"
    return None


def _caption_table_match_score(caption: CaptionCandidate, candidate: GridCandidate) -> tuple[float, dict]:
    caption_box, table_box = caption.bbox, candidate.bbox
    x_overlap = interval_overlap_ratio(caption_box.x0, caption_box.x1, table_box.x0, table_box.x1)
    if x_overlap < 0.15:
        return 0.0, {}
    if caption_box.y1 <= table_box.y0 + 4:
        gap = max(0.0, table_box.y0 - caption_box.y1)
        direction = "above"
    elif caption_box.y0 >= table_box.y1 - 4:
        gap = max(0.0, caption_box.y0 - table_box.y1)
        direction = "below"
    elif overlap_ratio(caption_box, table_box) > 0.2:
        gap = 0.0
        direction = "overlap"
    else:
        return 0.0, {}
    max_gap = max(20.0, float(_caption_gap_limit(candidate, caption)))
    if gap > max_gap:
        return 0.0, {}
    direction_bonus = 0.13 if direction == "above" else 0.035
    score = (
        0.45
        + 0.22 * x_overlap
        + 0.16 * (1.0 - gap / max_gap)
        + 0.14 * candidate.confidence
        + direction_bonus
    )
    if direction == "overlap":
        score -= 0.35
    return min(1.0, max(0.0, score)), {
        "method": "table_grid_caption_adjacency",
        "direction": direction,
        "gap": round(gap, 2),
        "x_overlap": round(x_overlap, 4),
    }


def _caption_gap_limit(candidate: GridCandidate, caption: CaptionCandidate) -> int:
    page_hint = max(candidate.bbox.height, caption.bbox.height * 10.0)
    return max(90, min(180, int(page_hint * 0.35)))


def _match_table_captions(
    captions: Sequence[CaptionCandidate],
    candidates: Sequence[GridCandidate],
) -> dict[int, tuple[int, float, dict]]:
    possible: list[tuple[float, int, int, dict]] = []
    for caption_index, caption in enumerate(captions):
        if caption.kind != "table":
            continue
        for candidate_index, candidate in enumerate(candidates):
            score, basis = _caption_table_match_score(caption, candidate)
            if score > 0:
                possible.append((score, caption_index, candidate_index, basis))
    possible.sort(reverse=True, key=lambda item: item[0])
    used_captions: set[int] = set()
    used_candidates: set[int] = set()
    matches: dict[int, tuple[int, float, dict]] = {}
    for score, caption_index, candidate_index, basis in possible:
        if caption_index in used_captions or candidate_index in used_candidates:
            continue
        used_captions.add(caption_index)
        used_candidates.add(candidate_index)
        matches[candidate_index] = (caption_index, score, basis)
    return matches


def _collect_table_ocr_block(
    caption: CaptionCandidate,
    lines: Sequence[OCRLine],
    all_captions: Sequence[CaptionCandidate],
    page_width: int,
    page_height: int,
    direction: str,
) -> BBox | None:
    other_caption_boxes = [
        item.bbox for item in all_captions
        if item.id != caption.id and item.kind in {"figure", "table"}
    ]
    candidates = [
        line for line in lines
        if line.bbox.x1 > caption.bbox.x0 - 40 and line.bbox.x0 < caption.bbox.x1 + 40
    ]
    if direction == "below":
        candidates = [
            line for line in candidates
            if line.bbox.y0 >= caption.bbox.y1 - 2
            and line.bbox.y0 <= caption.bbox.y1 + 550
        ]
        candidates.sort(key=lambda line: line.bbox.y0)
    else:
        candidates = [
            line for line in candidates
            if line.bbox.y1 <= caption.bbox.y0 + 2
            and line.bbox.y1 >= caption.bbox.y0 - 550
        ]
        candidates.sort(key=lambda line: line.bbox.y1, reverse=True)
    if not candidates:
        return None
    first = candidates[0]
    first_gap = abs(first.bbox.y0 - caption.bbox.y1) if direction == "below" else abs(caption.bbox.y0 - first.bbox.y1)
    if first_gap > 52:
        return None
    heights = [line.bbox.height for line in candidates if line.bbox.height > 0]
    median_height = float(np.median(heights)) if heights else 18.0
    max_gap = max(28.0, median_height * 2.6)
    chosen: list[OCRLine] = [first]
    for line in candidates[1:]:
        if direction == "below":
            gap = line.bbox.y0 - max(item.bbox.y1 for item in chosen)
        else:
            gap = min(item.bbox.y0 for item in chosen) - line.bbox.y1
        if gap > max_gap:
            break
        line_center_y = line.bbox.center[1]
        blocked = False
        for box in other_caption_boxes:
            if box.y0 - 4 <= line_center_y <= box.y1 + 4:
                blocked = True
                break
        if blocked:
            break
        chosen.append(line)
    if len(chosen) < 2:
        return None
    x0 = min(line.bbox.x0 for line in chosen) - 12
    x1 = max(line.bbox.x1 for line in chosen) + 12
    y0 = min(line.bbox.y0 for line in chosen) - 10
    y1 = max(line.bbox.y1 for line in chosen) + 10
    return BBox(x0, y0, x1, y1).clip(page_width, page_height)


def _find_visual_block(
    caption: CaptionCandidate,
    binary: np.ndarray,
    page_width: int,
    page_height: int,
    direction: str,
    config: Config,
    table_boxes: Sequence[BBox],
) -> tuple[BBox, dict] | None:
    row_ink = binary.sum(axis=1).astype(np.int32)
    height = int(row_ink.shape[0])
    min_row_ink = max(2, int(round(page_width * 0.0025)))
    if direction == "above":
        start = int(round(caption.bbox.y0)) - 2
        limit = max(0, start - config.figure_search_distance)
        scan = range(start, limit - 1, -1)
    else:
        start = int(round(caption.bbox.y1)) + 2
        limit = min(height - 1, start + config.figure_search_distance)
        scan = range(start, limit + 1)

    first_y: int | None = None
    for y in scan:
        if row_ink[y] >= min_row_ink:
            first_y = y
            break
    if first_y is None:
        return None
    initial_gap = abs(first_y - (caption.bbox.y0 if direction == "above" else caption.bbox.y1))
    if initial_gap > config.caption_max_gap:
        return None

    blank_run = 0
    last_y = first_y
    if direction == "above":
        scan_after = range(first_y - 1, limit - 1, -1)
    else:
        scan_after = range(first_y + 1, limit + 1)
    for y in scan_after:
        if row_ink[y] >= min_row_ink:
            blank_run = 0
            last_y = y
        else:
            blank_run += 1
            if blank_run > config.figure_internal_blank_gap:
                break
    y0, y1 = (last_y, first_y + 1) if direction == "above" else (first_y, last_y + 1)
    if y1 - y0 < 24:
        return None

    # Ignore pixels belonging to a ruled table if a caption-bound table is nearby.
    column_counts = binary[y0:y1].sum(axis=0).astype(np.int32)
    for table_box in table_boxes:
        if table_box.y1 <= y0 or table_box.y0 >= y1:
            continue
        overlap = interval_overlap_ratio(y0, y1, table_box.y0, table_box.y1)
        if overlap > 0.25:
            left = max(0, int(table_box.x0) - 2)
            right = min(int(column_counts.shape[0]), int(table_box.x1) + 2)
            column_counts[left:right] = 0
    min_col_ink = max(1, int(round((y1 - y0) * 0.012)))
    occupied_x = np.flatnonzero(column_counts >= min_col_ink)
    if occupied_x.size == 0:
        occupied_x = np.flatnonzero(column_counts > 0)
    if occupied_x.size == 0:
        return None
    x0 = max(0, int(occupied_x[0]) - 2)
    x1 = min(page_width, int(occupied_x[-1]) + 3)
    if x1 - x0 < 24:
        return None
    bbox = BBox(float(x0), float(y0), float(x1), float(y1)).clip(page_width, page_height)
    for table_box in table_boxes:
        if overlap_ratio(bbox, table_box) > 0.32:
            return None
    return bbox, {
        "direction": direction,
        "caption_gap": initial_gap,
        "content_height": y1 - y0,
        "content_width": x1 - x0,
    }


def _infer_figure_region(
    caption: CaptionCandidate,
    binary: np.ndarray,
    ocr_lines: Sequence[OCRLine],
    table_boxes: Sequence[BBox],
    page_width: int,
    page_height: int,
    config: Config,
) -> tuple[BBox, float, dict] | None:
    graphic_binary = binary.copy()
    for line in ocr_lines:
        x0 = max(0, int(line.bbox.x0) - 1)
        y0 = max(0, int(line.bbox.y0) - 1)
        x1 = min(page_width, int(line.bbox.x1) + 2)
        y1 = min(page_height, int(line.bbox.y1) + 2)
        graphic_binary[y0:y1, x0:x1] = False
    attempts: list[tuple[BBox, dict, float]] = []
    for direction in ("above", "below"):
        result = _find_visual_block(
            caption, graphic_binary, page_width, page_height, direction, config, table_boxes
        )
        if result is None:
            result = _find_visual_block(
                caption, binary, page_width, page_height, direction, config, table_boxes
            )
        if result is None:
            continue
        bbox, basis = result
        expected_direction = 1.0 if direction == "above" else 0.0
        gap_factor = max(0.0, 1.0 - basis["caption_gap"] / max(1, config.caption_max_gap))
        area_ratio = bbox.area / float(page_width * page_height)
        area_factor = min(1.0, area_ratio / max(config.figure_max_area_ratio * 0.45, 0.01))
        score = 0.48 + 0.16 * gap_factor + 0.18 * area_factor + 0.11 * expected_direction
        attempts.append((bbox, basis, score))
    if not attempts:
        return None
    bbox, basis, score = max(attempts, key=lambda item: item[2])
    return bbox, min(0.96, score), basis


def _caption_line_overlap(caption: CaptionCandidate, generated: Sequence[CaptionCandidate]) -> bool:
    for other in generated:
        if other.id == caption.id:
            continue
        if iou(caption.bbox, other.bbox) > 0.72:
            return True
        if caption.text.strip() == other.text.strip() and iou(caption.bbox, other.bbox) > 0.35:
            return True
    return False


def detect_regions(
    *,
    page_id: str,
    logical_page_id: str,
    sequence: int,
    gray: np.ndarray,
    ocr_lines: Sequence[OCRLine],
    captions: Sequence[CaptionCandidate],
    config: Config,
    derived_captions: Sequence[CaptionCandidate] = (),
) -> tuple[list[Region], list[dict]]:
    height, width = gray.shape
    all_captions = list(captions)
    for generated in derived_captions:
        if not _caption_line_overlap(generated, all_captions):
            all_captions.append(generated)
    all_captions.sort(key=lambda item: (item.bbox.y0, item.bbox.x0))

    line_segments = extract_line_segments(gray, config)
    horizontal = [line for line in line_segments if line.orientation == "horizontal"]
    vertical = [line for line in line_segments if line.orientation == "vertical"]
    grid_candidates = _cluster_horizontal_lines(horizontal, vertical, width, height, config, all_captions)
    matches = _match_table_captions(all_captions, grid_candidates)

    filtered: list[dict] = []
    table_regions: list[Region] = []
    used_grids: set[int] = set()
    for grid_index, candidate in enumerate(grid_candidates):
        caption_index: int | None = None
        match_score = candidate.confidence
        match_basis: dict = {"method": "image_line_lattice"}
        if grid_index in matches:
            caption_index, match_score, match_basis = matches[grid_index]
            used_grids.add(grid_index)
        elif not (
            len(candidate.horizontal_lines) >= max(3, config.table_min_horizontal_lines)
            and len(_cluster_positions([line.pos for line in candidate.vertical_lines], 3.0)) >= 3
            and _grid_crossing_quality(candidate) >= 0.45
            and candidate.confidence >= 0.62
        ):
            continue
        reason = _area_aspect_reason(candidate.bbox, width, height, "table", config)
        if reason:
            filtered.append(
                {
                    "kind": "table",
                    "bbox": candidate.bbox.as_list(2),
                    "source": "image_line_lattice",
                    "reason": reason,
                    "confidence": round(candidate.confidence, 4),
                }
            )
            continue
        caption = all_captions[caption_index] if caption_index is not None else None
        confidence = min(0.99, 0.6 * candidate.confidence + 0.4 * match_score)
        table_regions.append(
            Region(
                id="",
                kind="table",
                bbox=candidate.bbox,
                confidence=confidence,
                source="image_grid+caption" if caption else "image_grid",
                page_id=page_id,
                logical_page_id=logical_page_id,
                sequence=sequence,
                caption_id=caption.id if caption else None,
                caption_text=caption.text if caption else None,
                label=caption.label if caption else None,
                caption_match=match_basis,
                metadata={
                    "n_horizontal_lines": len(candidate.horizontal_lines),
                    "n_vertical_lines": len(_cluster_positions([line.pos for line in candidate.vertical_lines], 3.0)),
                },
            )
        )

    # A caption whose table grid was not detected still produces an OCR-anchored,
    # explicitly inferred candidate instead of silently losing the page.
    matched_caption_ids = {
        all_captions[item[0]].id for item in matches.values() if item[0] is not None
    }
    table_boxes_for_figures = [region.bbox for region in table_regions]
    for caption in all_captions:
        if caption.kind != "table" or caption.id in matched_caption_ids:
            continue
        if caption.raw.get("derived") or any(
            overlap_ratio(caption.bbox, table.bbox) > 0.6 for table in table_regions
        ):
            continue
        fallback = None
        for direction in ("below", "above"):
            fallback = _collect_table_ocr_block(caption, ocr_lines, all_captions, width, height, direction)
            if fallback is not None:
                break
        if fallback is None:
            filtered.append(
                {
                    "kind": "table",
                    "bbox": caption.bbox.as_list(2),
                    "source": "caption_without_content",
                    "reason": "no_adjacent_table_content",
                    "confidence": 0.0,
                }
            )
            continue
        reason = _area_aspect_reason(fallback, width, height, "table", config)
        if reason:
            filtered.append(
                {
                    "kind": "table",
                    "bbox": fallback.as_list(2),
                    "source": "ocr_fallback",
                    "reason": reason,
                    "confidence": 0.45,
                }
            )
            continue
        table_regions.append(
            Region(
                id="",
                kind="table",
                bbox=fallback,
                confidence=0.5,
                source="ocr_caption_fallback",
                page_id=page_id,
                logical_page_id=logical_page_id,
                sequence=sequence,
                caption_id=caption.id,
                caption_text=caption.text,
                label=caption.label,
                caption_match={"method": "caption_ocr_adjacency", "direction": "below_or_above"},
                metadata={"structure_hint": "inferred"},
            )
        )
        table_boxes_for_figures.append(fallback)

    binary = build_binary(gray, config.line_dark_threshold)
    figure_regions: list[Region] = []
    for caption in all_captions:
        if caption.kind != "figure":
            continue
        result = _infer_figure_region(
            caption, binary, ocr_lines, table_boxes_for_figures, width, height, config
        )
        if result is None:
            filtered.append(
                {
                    "kind": "figure",
                    "bbox": caption.bbox.as_list(2),
                    "source": "caption_without_visual_content",
                    "reason": "no_adjacent_visual_content",
                    "confidence": 0.0,
                }
            )
            continue
        bbox, confidence, basis = result
        reason = _area_aspect_reason(bbox, width, height, "figure", config)
        if reason:
            filtered.append(
                {
                    "kind": "figure",
                    "bbox": bbox.as_list(2),
                    "source": "ink_adjacency",
                    "reason": reason,
                    "confidence": round(confidence, 4),
                }
            )
            continue
        figure_regions.append(
            Region(
                id="",
                kind="figure",
                bbox=bbox,
                confidence=confidence,
                source="figure_caption+ink",
                page_id=page_id,
                logical_page_id=logical_page_id,
                sequence=sequence,
                caption_id=caption.id,
                caption_text=caption.text,
                label=caption.label,
                caption_match={
                    "method": "caption_visual_adjacency",
                    **basis,
                    "label_number": caption.label,
                },
            )
        )

    # Tables take precedence over accidental figure overlaps; then remove duplicate
    # figures produced by nearby duplicate title candidates.
    figure_regions = [
        figure for figure in figure_regions
        if not any(overlap_ratio(figure.bbox, table.bbox) > 0.35 for table in table_regions)
    ]
    unique_figures: list[Region] = []
    for figure in sorted(figure_regions, key=lambda item: -item.confidence):
        if any(iou(figure.bbox, existing.bbox) >= config.region_duplicate_iou for existing in unique_figures):
            continue
        unique_figures.append(figure)
    unique_figures.sort(key=lambda item: (item.bbox.y0, item.bbox.x0))

    all_regions = sorted(table_regions, key=lambda item: (item.bbox.y0, item.bbox.x0)) + unique_figures
    counters = {"table": 0, "figure": 0}
    for region in all_regions:
        counters[region.kind] += 1
        region.id = f"region_{page_id}_{region.kind}_{counters[region.kind]:03d}"
    return all_regions, filtered


def _grid_crossing_quality(candidate: GridCandidate) -> float:
    """Measure whether horizontal rules actually cross a repeated column lattice.

    Chart axes can contain three long horizontal strokes, but only the baseline
    intersects the bars. Ruled tables have most horizontal lines crossing all
    column separators.
    """
    vertical_positions = _cluster_positions(
        [line.pos for line in candidate.vertical_lines], tolerance=3.0
    )
    if len(vertical_positions) < 2 or not candidate.horizontal_lines:
        return 0.0
    required_crossings = max(2, min(4, len(vertical_positions)))
    crossing_lines = 0
    for horizontal in candidate.horizontal_lines:
        crossed: set[int] = set()
        for index, x_position in enumerate(vertical_positions):
            if not (horizontal.start - 4 <= x_position <= horizontal.end + 4):
                continue
            if any(
                abs(vertical.pos - x_position) <= 3.0
                and vertical.start - 4 <= horizontal.pos <= vertical.end + 4
                for vertical in candidate.vertical_lines
            ):
                crossed.add(index)
        if len(crossed) >= required_crossings:
            crossing_lines += 1
    return crossing_lines / len(candidate.horizontal_lines)

