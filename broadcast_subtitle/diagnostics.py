from __future__ import annotations

import html
import json
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Protocol

from PIL import Image, ImageDraw, ImageFont

from .layout import LayoutResult
from .model import Subtitle, format_timecode
from .render import render_image
from .shaping import joining_type


class ArtifactLike(Protocol):
    cue: Subtitle
    layout: LayoutResult
    image_path: str | None
    image_sha256: str


@dataclass
class Anomaly:
    cue_id: str
    start_ms: int
    end_ms: int
    char_index: int
    char: str
    category: str
    message: str
    related_index: int | None = None
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "cue_id": self.cue_id,
            "timecode": format_timecode(self.start_ms),
            "end_timecode": format_timecode(self.end_ms),
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "char_index": self.char_index,
            "char": self.char,
            "category": self.category,
            "message": self.message,
        }
        if self.related_index is not None:
            data["related_index"] = self.related_index
        if self.line is not None:
            data["line"] = self.line
        return data


def _is_orphan_char(character: str) -> bool:
    if not character or character.isspace():
        return False
    if unicodedata.category(character).startswith("P"):
        return True
    return joining_type(character) in {"D", "R", "L", "C"}


def _line_tokens(layout: LayoutResult, line_number: int) -> list[list[Any]]:
    line = layout.lines[line_number]
    tokens: list[list[Any]] = []
    for glyph in line.glyphs:
        if glyph.char.isspace():
            if tokens and tokens[-1]:
                tokens.append([])
            continue
        if not tokens:
            tokens.append([])
        tokens[-1].append(glyph)
    return [token for token in tokens if token]


def detect_anomalies(cue: Subtitle, layout: LayoutResult) -> list[Anomaly]:
    anomalies: list[Anomaly] = []
    for item in layout.shape.bidi.anomalies:
        character = layout.text[item.char_index] if item.char_index < len(layout.text) else ""
        anomalies.append(
            Anomaly(
                cue_id=cue.id,
                start_ms=cue.start_ms,
                end_ms=cue.end_ms,
                char_index=item.char_index,
                char=character,
                category=item.category,
                message=item.message,
                related_index=item.related_index,
            )
        )

    for glyph in layout.glyphs:
        if glyph.missing:
            anomalies.append(
                Anomaly(
                    cue_id=cue.id,
                    start_ms=cue.start_ms,
                    end_ms=cue.end_ms,
                    char_index=glyph.logical_index,
                    char=glyph.char,
                    category="missing_glyph",
                    message=(
                        f"U+{ord(glyph.char):04X} has no glyph in "
                        f"{Path(layout.font_path).name}; square marker used"
                    ),
                    line=glyph.line_number,
                )
            )

    seen_orphans: set[tuple[int, str, int | None]] = set()
    for line in layout.lines:
        tokens = _line_tokens(layout, line.number)
        if not tokens:
            continue
        for edge, token in (("start", tokens[0]), ("end", tokens[-1])):
            if len(token) != 1:
                continue
            glyph = token[0]
            if not _is_orphan_char(glyph.char):
                continue
            key = (glyph.logical_index, edge, line.number)
            if key in seen_orphans:
                continue
            seen_orphans.add(key)
            anomalies.append(
                Anomaly(
                    cue_id=cue.id,
                    start_ms=cue.start_ms,
                    end_ms=cue.end_ms,
                    char_index=glyph.logical_index,
                    char=glyph.char,
                    category=f"orphan_line_{edge}",
                    message=(
                        f"line {line.number + 1} {edge} contains a lone "
                        f"joining/punctuation character {glyph.char!r}"
                    ),
                    line=line.number,
                )
            )
        if line.forced_join_break:
            anomalies.append(
                Anomaly(
                    cue_id=cue.id,
                    start_ms=cue.start_ms,
                    end_ms=cue.end_ms,
                    char_index=line.logical_start,
                    char=layout.text[line.logical_start : line.logical_start + 1],
                    category="orphan_forced_join_break",
                    message=(
                        f"line {line.number + 1} was forced to cut an Arabic joining "
                        "context because the word exceeded the safe width"
                    ),
                    line=line.number,
                )
            )

    unique: dict[tuple[str, int, str, int | None], Anomaly] = {}
    for anomaly in anomalies:
        key = (
            anomaly.category,
            anomaly.char_index,
            anomaly.cue_id,
            anomaly.related_index,
        )
        unique[key] = anomaly
    return sorted(
        unique.values(),
        key=lambda item: (
            item.start_ms,
            item.cue_id,
            item.char_index,
            item.category,
        ),
    )


def anomaly_counts(anomalies: Iterable[Anomaly]) -> dict[str, int]:
    return dict(sorted(Counter(anomaly.category for anomaly in anomalies).items()))


def diagnostic_record(artifact: ArtifactLike, anomalies: list[Anomaly]) -> dict[str, Any]:
    layout = artifact.layout
    return {
        "cue_id": artifact.cue.id,
        "language": artifact.cue.language,
        "timecode": format_timecode(artifact.cue.start_ms),
        "end_timecode": format_timecode(artifact.cue.end_ms),
        "text": layout.text,
        "paragraph_direction": layout.shape.bidi.paragraph_direction,
        "logical_to_visual": layout.shape.bidi.logical_to_visual,
        "visual_to_logical": layout.shape.bidi.visual_to_logical,
        "visual_text": layout.shape.bidi.visual_text,
        "line_breaks": [list(pair) for pair in layout.line_break_signature()],
        "lines": [
            {
                "number": line.number,
                "logical_start": line.logical_start,
                "logical_end": line.logical_end,
                "break_reason": line.break_reason,
                "forced_join_break": line.forced_join_break,
                "baseline_y": line.baseline_y,
                "x_start": round(line.x_start, 4),
                "x_end": round(line.x_end, 4),
                "width": round(line.width, 4),
                "visual_order": line.visual_order,
                "visual_text": "".join(glyph.render_char for glyph in line.glyphs),
                "glyphs": [
                    {
                        "logical_index": glyph.logical_index,
                        "char": glyph.char,
                        "render_char": glyph.render_char,
                        "x": round(glyph.x, 4),
                        "baseline_y": glyph.baseline_y,
                        "ink_bbox": list(glyph.ink_bbox) if glyph.ink_bbox else None,
                    }
                    for glyph in line.glyphs
                ],
            }
            for line in layout.lines
        ],
        "overlay_image": artifact.image_path,
        "overlay_sha256": artifact.image_sha256,
        "anomalies": [anomaly.to_dict() for anomaly in anomalies],
    }


def _debug_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    for candidate in candidates:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def build_diagnostic_image(
    artifact: ArtifactLike,
    output_path: str | Path,
    anomalies: list[Anomaly],
) -> Path:
    layout = artifact.layout
    width, height = layout.canvas_size
    image = Image.new("RGBA", (width, height), (15, 22, 34, 255))
    draw = ImageDraw.Draw(image, "RGBA")
    for y in range(80, height):
        ratio = (y - 80) / max(1, height - 80)
        color = (
            int(20 + 18 * ratio),
            int(31 + 21 * ratio),
            int(46 + 24 * ratio),
            255,
        )
        draw.line((0, y, width, y), fill=color)
    draw.rectangle((0, 0, width, 76), fill=(8, 13, 21, 255))
    title_font = _debug_font(20)
    small_font = _debug_font(14)
    draw.text(
        (24, 12),
        f"{artifact.cue.id}  {format_timecode(artifact.cue.start_ms)} - "
        f"{format_timecode(artifact.cue.end_ms)}  [{artifact.cue.language}]",
        font=title_font,
        fill=(225, 240, 255, 255),
    )
    draw.text(
        (24, 42),
        f"direction={layout.shape.bidi.paragraph_direction}  "
        f"lines={len(layout.lines)}  anomalies={len(anomalies)}  "
        f"sha={artifact.image_sha256[:16]}",
        font=small_font,
        fill=(140, 190, 220, 255),
    )

    safe_x, safe_y, safe_width, safe_height = layout.style.safe_area
    draw.rectangle(
        (safe_x, safe_y, safe_x + safe_width, safe_y + safe_height),
        outline=(62, 170, 220, 180),
        width=2,
    )
    overlay, _rendered = render_image(layout)
    image.alpha_composite(overlay)
    for line in layout.lines:
        y = line.baseline_y
        dash = 12
        for x in range(int(line.x_start), int(line.x_end), dash * 2):
            draw.line(
                (x, y, min(x + dash, int(line.x_end)), y),
                fill=(255, 184, 64, 130),
                width=1,
            )
        draw.text(
            (max(8, safe_x - 94), y - 10),
            f"L{line.number + 1} {line.logical_start}:{line.logical_end}",
            font=small_font,
            fill=(255, 205, 120, 230),
        )
        draw.text(
            (int(line.x_start), y + 6),
            f"baseline={y} x={line.x_start:.1f}..{line.x_end:.1f}",
            font=small_font,
            fill=(255, 210, 150, 210),
        )
    if anomalies:
        draw.text(
            (safe_x, safe_y + safe_height + 10),
            " / ".join(sorted({item.category for item in anomalies})),
            font=small_font,
            fill=(255, 125, 125, 240),
        )
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, format="PNG", optimize=False, compress_level=9)
    return path


def write_diagnostic_index(
    output_dir: str | Path,
    records: list[dict[str, Any]],
) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    rows: list[str] = []
    for record in records:
        image = record.get("diagnostic_image", "")
        anomaly_count = len(record.get("anomalies", []))
        rows.append(
            "<section>"
            f"<h2>{html.escape(record['cue_id'])} "
            f"<small>{html.escape(record['timecode'])}</small></h2>"
            f"<p><code>{html.escape(record['text'])}</code></p>"
            f"<p>breaks: {html.escape(str(record['line_breaks']))} "
            f"| anomalies: {anomaly_count}</p>"
            f"<img src=\"{html.escape(image)}\" alt=\"{html.escape(record['cue_id'])}\">"
            "</section>"
        )
    document = (
        "<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
        "<title>Broadcast subtitle diagnostics</title>"
        "<style>body{background:#101722;color:#e5eef8;font-family:sans-serif;"
        "max-width:1320px;margin:24px auto}section{margin:28px 0;"
        "border-top:1px solid #33465c;padding-top:12px}img{width:100%;height:auto;"
        "background:#000}code{color:#9fd2ff}small{color:#8ca7c0;font-weight:normal}"
        "</style></head><body><h1>Broadcast subtitle diagnostics</h1>"
        + "".join(rows)
        + "</body></html>\n"
    )
    path = output / "index.html"
    path.write_text(document, encoding="utf-8")
    return path


def write_json(path: str | Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
