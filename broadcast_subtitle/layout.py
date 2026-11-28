from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .font import Face, FontBook
from .marks import mark_geometry
from .model import Style, Subtitle
from .shaping import ShapedGlyph, ShapeResult, break_inside_joining, shape_text


@dataclass(frozen=True)
class Cluster:
    start: int
    end: int
    width: float


@dataclass
class LayoutGlyph:
    logical_index: int
    visual_position: int
    line_number: int
    char: str
    shaped_char: str
    render_char: str
    form: str
    cluster: int
    advance: float
    x: float
    baseline_y: int
    cell_bbox: tuple[int, int, int, int]
    ink_bbox: tuple[int, int, int, int] | None
    level: int
    resolved_type: str
    missing: bool
    fallback: bool
    mirrored: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_index": self.logical_index,
            "visual_position": self.visual_position,
            "line": self.line_number,
            "char": self.char,
            "shaped_char": self.shaped_char,
            "render_char": self.render_char,
            "form": self.form,
            "cluster": self.cluster,
            "advance": round(self.advance, 4),
            "x": round(self.x, 4),
            "baseline_y": self.baseline_y,
            "draw_x": round(self.x),
            "cell_bbox": list(self.cell_bbox),
            "ink_bbox": list(self.ink_bbox) if self.ink_bbox is not None else None,
            "level": self.level,
            "resolved_type": self.resolved_type,
            "missing": self.missing,
            "fallback": self.fallback,
            "mirrored": self.mirrored,
        }

    def coordinate_signature(self) -> tuple[Any, ...]:
        return (
            self.logical_index,
            self.line_number,
            round(self.x, 4),
            self.baseline_y,
            round(self.advance, 4),
        )


@dataclass
class LayoutLine:
    number: int
    logical_start: int
    logical_end: int
    baseline_y: int
    x_start: float
    x_end: float
    width: float
    alignment: str
    visual_order: list[int]
    glyphs: list[LayoutGlyph]
    break_reason: str = "paragraph_end"
    forced_join_break: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "logical_start": self.logical_start,
            "logical_end": self.logical_end,
            "baseline_y": self.baseline_y,
            "x_start": round(self.x_start, 4),
            "x_end": round(self.x_end, 4),
            "width": round(self.width, 4),
            "alignment": self.alignment,
            "break_reason": self.break_reason,
            "forced_join_break": self.forced_join_break,
            "visual_order": self.visual_order,
            "visual_text": "".join(glyph.render_char for glyph in self.glyphs),
            "glyphs": [glyph.to_dict() for glyph in self.glyphs],
        }


@dataclass
class LayoutResult:
    subtitle_id: str
    language: str
    text: str
    style_id: str
    style: Style
    lines: list[LayoutLine]
    shape: ShapeResult
    canvas_size: tuple[int, int]
    font_path: str
    missing_count: int = 0
    forced_join_break_count: int = 0

    @property
    def glyphs(self) -> list[LayoutGlyph]:
        return [glyph for line in self.lines for glyph in line.glyphs]

    def line_break_signature(self) -> list[tuple[int, int]]:
        return [(line.logical_start, line.logical_end) for line in self.lines]

    def glyph_coordinate_signature(self) -> list[tuple[Any, ...]]:
        return [glyph.coordinate_signature() for glyph in self.glyphs]

    def to_dict(self, include_bidi_chars: bool = False) -> dict[str, Any]:
        return {
            "subtitle_id": self.subtitle_id,
            "language": self.language,
            "style_id": self.style_id,
            "text": self.text,
            "canvas_size": list(self.canvas_size),
            "font_path": self.font_path,
            "font_size": self.style.font_size,
            "line_height": self.style.line_height,
            "safe_area": list(self.style.safe_area),
            "alignment": self.style.alignment,
            "missing_count": self.missing_count,
            "forced_join_break_count": self.forced_join_break_count,
            "line_breaks": [list(pair) for pair in self.line_break_signature()],
            "lines": [line.to_dict() for line in self.lines],
            "shaping": self.shape.to_dict(include_bidi_chars=include_bidi_chars),
        }


def _build_clusters(shape: ShapeResult) -> list[Cluster]:
    groups: list[list[ShapedGlyph]] = []
    for glyph in shape.glyphs:
        if groups and glyph.cluster == groups[-1][0].cluster:
            groups[-1].append(glyph)
        else:
            groups.append([glyph])
    result: list[Cluster] = []
    for group in groups:
        result.append(
            Cluster(
                start=min(glyph.logical_index for glyph in group),
                end=max(glyph.logical_index for glyph in group) + 1,
                width=sum(glyph.advance for glyph in group),
            )
        )
    return result


def _cluster_text(text: str, cluster: Cluster) -> str:
    return text[cluster.start : cluster.end]


def _cluster_is_space(text: str, cluster: Cluster) -> bool:
    return all(character.isspace() for character in _cluster_text(text, cluster))


def _cluster_chars(text: str, cluster: Cluster) -> str:
    return _cluster_text(text, cluster)


def _split_long_word(
    word: list[int],
    clusters: list[Cluster],
    widths: list[float],
    text: str,
    maximum_width: float,
) -> tuple[list[tuple[list[int], str, bool]], bool]:
    """Split one oversized whitespace-free word at grapheme boundaries."""

    lines: list[tuple[list[int], str, bool]] = []
    start = 0
    forced_any = False
    while start < len(word):
        current_width = 0.0
        last_fit = start
        for position in range(start, len(word)):
            cluster_width = clusters[word[position]].width
            if position > start and current_width + cluster_width > maximum_width:
                break
            current_width += cluster_width
            last_fit = position + 1
        if last_fit == len(word):
            lines.append((word[start:last_fit], "soft", False))
            break

        safe_break = None
        for boundary in range(last_fit, start, -1):
            previous_cluster = word[boundary - 1]
            next_cluster = word[boundary]
            previous_text = _cluster_chars(text, clusters[previous_cluster])
            next_text = _cluster_chars(text, clusters[next_cluster])
            if not previous_text or not next_text:
                safe_break = boundary
                break
            if not break_inside_joining(previous_text[-1], next_text[0]):
                safe_break = boundary
                break
        if safe_break is None:
            safe_break = last_fit
            forced_any = True
            reason = "forced_join"
        else:
            reason = "soft"
        if safe_break <= start:
            safe_break = start + 1
            forced_any = True
            reason = "forced_join"
        lines.append((word[start:safe_break], reason, reason == "forced_join"))
        start = safe_break
    return lines, forced_any


def _break_lines(
    text: str, shape: ShapeResult, maximum_width: float
) -> tuple[list[tuple[int, int, str, bool]], int]:
    clusters = _build_clusters(shape)
    if not clusters:
        return [], 0
    glyph_by_index = {glyph.logical_index: glyph for glyph in shape.glyphs}

    # A word is a whitespace-free sequence of clusters.  Separators are stored
    # separately so a line can discard them at its trailing edge.
    words: list[tuple[list[int], list[int]]] = []
    position = 0
    while position < len(clusters):
        separators: list[int] = []
        while position < len(clusters) and _cluster_is_space(
            text, clusters[position]
        ):
            separators.append(position)
            position += 1
        word: list[int] = []
        while position < len(clusters) and not _cluster_is_space(
            text, clusters[position]
        ):
            word.append(position)
            position += 1
        if word:
            words.append((separators, word))

    lines: list[tuple[int, int, str, bool]] = []
    current: list[int] = []
    current_width = 0.0
    forced_count = 0

    def flush(reason: str) -> None:
        nonlocal current, current_width
        if not current:
            return
        content = [cluster_number for cluster_number in current]
        start = clusters[content[0]].start
        end = clusters[content[-1]].end
        lines.append((start, end, reason, False))
        current = []
        current_width = 0.0

    for separators, word in words:
        word_width = sum(clusters[number].width for number in word)
        separator_width = sum(clusters[number].width for number in separators)
        required = (separator_width if current else 0.0) + word_width
        if current and current_width + required > maximum_width + 1e-9:
            flush("space")
        if word_width > maximum_width + 1e-9 and not current:
            split_lines, forced = _split_long_word(
                word, clusters, [cluster.width for cluster in clusters], text, maximum_width
            )
            for split_word, reason, forced_break in split_lines:
                start = clusters[split_word[0]].start
                end = clusters[split_word[-1]].end
                lines.append((start, end, reason, forced_break))
            if forced:
                forced_count += 1
            current = []
            current_width = 0.0
            continue
        if current:
            current.extend(separators)
            current_width += separator_width
        current.extend(word)
        current_width += word_width

    flush("paragraph_end")

    # Drop empty lines and normalize duplicate boundaries.
    cleaned: list[tuple[int, int, str, bool]] = []
    for start, end, reason, forced in lines:
        if end <= start:
            continue
        if cleaned and cleaned[-1][0] == start and cleaned[-1][1] == end:
            continue
        cleaned.append((start, end, reason, forced))
    return cleaned, forced_count


def _line_visual_order(
    glyphs: list[ShapedGlyph],
    text: str,
) -> list[int]:
    order = list(range(len(glyphs)))
    levels = [glyph.level for glyph in glyphs]
    maximum = max(levels, default=0)
    minimum_odd = min((level for level in levels if level % 2), default=maximum + 1)
    for level in range(maximum, minimum_odd - 1, -1):
        start = 0
        while start < len(order):
            if levels[order[start]] < level:
                start += 1
                continue
            end = start
            while end + 1 < len(order) and levels[order[end + 1]] >= level:
                end += 1
            order[start : end + 1] = reversed(order[start : end + 1])
            start = end + 1
    return order


def _alignment_x(
    alignment: str,
    direction: str,
    safe_x: int,
    safe_width: int,
    line_width: float,
) -> float:
    alignment = alignment.lower()
    if alignment == "start":
        alignment = "right" if direction == "rtl" else "left"
    elif alignment == "end":
        alignment = "left" if direction == "rtl" else "right"
    if alignment == "center":
        return safe_x + (safe_width - line_width) / 2.0
    if alignment == "right":
        return safe_x + safe_width - line_width
    return float(safe_x)


def layout_subtitle(
    subtitle: Subtitle,
    style: Style,
    canvas_size: tuple[int, int] = (1280, 720),
    font_book: FontBook | None = None,
    shape_result: ShapeResult | None = None,
) -> LayoutResult:
    book = font_book or FontBook()
    face: Face = book.face(style)
    shape = shape_result or shape_text(subtitle.text, style, book)
    line_specs, forced_count = _break_lines(
        subtitle.text, shape, float(style.content_width)
    )
    if not line_specs:
        raise ValueError(f"subtitle {subtitle.id} produced no layout lines")

    glyphs_by_index = {glyph.logical_index: glyph for glyph in shape.glyphs}
    safe_x, safe_y, safe_width, safe_height = style.safe_area
    last_baseline = safe_y + face.ascent + (len(line_specs) - 1) * style.line_height
    if last_baseline + face.descent > safe_y + safe_height:
        raise ValueError(
            f"subtitle {subtitle.id} needs {len(line_specs)} lines and does not fit "
            f"the {safe_width}x{safe_height} safe area at font size "
            f"{style.font_size} / line height {style.line_height:g}"
        )
    lines: list[LayoutLine] = []
    for line_number, (start, end, reason, forced) in enumerate(line_specs):
        line_glyphs = [
            glyphs_by_index[index]
            for index in sorted(glyphs_by_index)
            if start <= index < end
        ]
        visual_positions = _line_visual_order(line_glyphs, subtitle.text)
        visual_glyphs = [line_glyphs[position] for position in visual_positions]
        line_width = sum(glyph.advance for glyph in visual_glyphs)
        x_start = _alignment_x(
            style.alignment, shape.bidi.paragraph_direction, safe_x, safe_width, line_width
        )
        baseline = int(
            round(safe_y + face.ascent + line_number * style.line_height)
        )
        cursor = x_start
        placed: list[LayoutGlyph] = []
        for visual_position, glyph in enumerate(visual_glyphs):
            draw_x = float(round(cursor))
            cell = (
                int(round(cursor)),
                baseline - face.descent,
                int(round(cursor + glyph.advance)),
                baseline + face.descent,
            )
            relative_ink = (
                None
                if glyph.form == "format"
                or (glyph.missing and not face.has_glyph(glyph.render_char))
                else face.ink_bbox(glyph.render_char)
            )
            if relative_ink is None:
                ink = None
            else:
                x0, y0, x1, y1 = relative_ink
                ink = (draw_x + x0, baseline + y0, draw_x + x1, baseline + y1)
            placed.append(
                LayoutGlyph(
                    logical_index=glyph.logical_index,
                    visual_position=visual_position,
                    line_number=line_number,
                    char=glyph.char,
                    shaped_char=glyph.shaped_char,
                    render_char=glyph.render_char,
                    form=glyph.form,
                    cluster=glyph.cluster,
                    advance=glyph.advance,
                    x=cursor,
                    baseline_y=baseline,
                    cell_bbox=cell,
                    ink_bbox=ink,
                    level=glyph.level,
                    resolved_type=glyph.resolved_type,
                    missing=glyph.missing,
                    fallback=glyph.fallback,
                    mirrored=glyph.mirrored,
                )
            )
            cursor += glyph.advance

        # Combining marks have zero advance; center their compact Pillow mask
        # over the associated base glyph rather than drawing an isolated dotted
        # circle at the next pen position.
        by_index = {glyph.logical_index: glyph for glyph in placed}
        for visual_position, glyph in enumerate(placed):
            if glyph.form != "transparent" or glyph.missing:
                continue
            base = None
            for candidate in sorted(by_index.values(), key=lambda item: item.logical_index):
                if (
                    candidate.cluster == glyph.cluster
                    and candidate.form != "transparent"
                    and candidate.logical_index < glyph.logical_index
                ):
                    base = candidate
            if base is None:
                continue
            geometry = mark_geometry(glyph.char, style.font_size)
            mark_x = base.x + (base.advance - geometry.width) / 2.0
            glyph.x = mark_x
            glyph.cell_bbox = (
                int(round(mark_x)),
                glyph.baseline_y + geometry.top_offset,
                int(round(mark_x + geometry.width)),
                glyph.baseline_y + geometry.top_offset + geometry.height,
            )
            mask_bbox = geometry.mask_bbox()
            if mask_bbox is None:
                glyph.ink_bbox = None
            else:
                x0, y0, x1, y1 = mask_bbox
                glyph.ink_bbox = (
                    int(round(mark_x)) + x0,
                    glyph.baseline_y + geometry.top_offset + y0,
                    int(round(mark_x)) + x1,
                    glyph.baseline_y + geometry.top_offset + y1,
                )
        lines.append(
            LayoutLine(
                number=line_number,
                logical_start=start,
                logical_end=end,
                baseline_y=baseline,
                x_start=x_start,
                x_end=cursor,
                width=line_width,
                alignment=style.alignment,
                visual_order=[glyph.logical_index for glyph in visual_glyphs],
                glyphs=placed,
                break_reason=reason,
                forced_join_break=forced,
            )
        )

    missing_count = sum(1 for glyph in shape.glyphs if glyph.missing)
    return LayoutResult(
        subtitle_id=subtitle.id,
        language=subtitle.language,
        text=subtitle.text,
        style_id=subtitle.style_id,
        style=style,
        lines=lines,
        shape=shape,
        canvas_size=canvas_size,
        font_path=str(face.path),
        missing_count=missing_count,
        forced_join_break_count=forced_count,
    )
