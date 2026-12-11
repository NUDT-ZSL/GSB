#!/usr/bin/env python3
"""Build the local two-axis CJK variable font used by the yard table.

Only characters present in the checked-in workbench sources are retained.  The
result is deterministic and intentionally small enough for the restricted gate
link.  The generated WOFF2 is committed so a normal Node build never depends on
Python or fontTools.
"""

from __future__ import annotations

import json
from pathlib import Path

from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, SourceDescriptor
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.woff2 import compress
from fontTools.varLib import build

ROOT = Path(__file__).resolve().parent.parent
REGULAR = Path("/home/liang/.cache/gsb-cjk-fonts/NotoSansCJKsc-Regular.otf")
OUTPUT = ROOT / "public/assets/gantry-var.woff2"
MANIFEST = ROOT / "data/font-manifest.json"
WORK = ROOT / ".tmp/font"

if not REGULAR.exists():
    raise SystemExit(f"missing source font: {REGULAR}")


def used_characters() -> str:
    paths = [
        ROOT / "index.html",
        ROOT / "data/workspace.json",
        *sorted((ROOT / "src").glob("*.ts")),
        *sorted((ROOT / "src").glob("*.css")),
    ]
    text = "".join(path.read_text(encoding="utf-8") for path in paths if path.exists())
    text += "箱位集装箱堆场闸口值班调度员船名航次作业状态待装船已放行查验中空箱区提单单据"
    text += "".join(chr(code) for code in range(32, 127))
    return "".join(dict.fromkeys(text))


chars = used_characters()
source = TTFont(REGULAR)
cmap = source.getBestCmap()
charstrings = source["CFF "].cff.topDictIndex[0].CharStrings

glyph_pairs: list[tuple[str, str]] = []
seen: set[str] = set()
for char in chars:
    source_name = cmap.get(ord(char))
    if source_name and source_name not in seen:
        seen.add(source_name)
        glyph_pairs.append((char, source_name))

glyph_order = [".notdef"]
glyph_names: dict[str, str] = {}
for char, source_name in glyph_pairs:
    target_name = f"u{ord(char):04X}"
    glyph_names[source_name] = target_name
    glyph_order.append(target_name)


def make_master(path: Path, width_scale: float, weight_scale: float) -> None:
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(glyph_order)
    builder.setupCharacterMap(
        {ord(char): glyph_names[source_name] for char, source_name in glyph_pairs}
    )
    glyphs = {}
    metrics = {}

    for char, source_name in glyph_pairs:
        target_name = glyph_names[source_name]
        pen = TTGlyphPen(None)
        if char == " ":
            empty = TTGlyphPen(None)
            glyph = empty.glyph()
        else:
            recording = RecordingPen()
            charstrings[source_name].draw(recording)
            # A small radial adjustment provides a real wght delta while keeping
            # the source contour point counts compatible across all masters.
            center_x = 500.0
            center_y = 300.0
            matrix = (
                width_scale * weight_scale,
                0,
                0,
                weight_scale,
                width_scale * (center_x - center_x * weight_scale),
                center_y - center_y * weight_scale,
            )
            quadratic = Cu2QuPen(TransformPen(pen, matrix), 0.6, reverse_direction=True)
            recording.replay(quadratic)
            glyph = pen.glyph()
        glyphs[target_name] = glyph
        original_advance = source["hmtx"][source_name][0]
        advance = round(original_advance * width_scale * (1 + (weight_scale - 1) * 0.2))
        metrics[target_name] = (advance, 0)

    notdef_pen = TTGlyphPen(None)
    notdef_pen.moveTo((80, 0))
    notdef_pen.lineTo((80, 700))
    notdef_pen.lineTo((520, 700))
    notdef_pen.lineTo((520, 0))
    notdef_pen.closePath()
    glyphs[".notdef"] = notdef_pen.glyph()
    metrics[".notdef"] = (600, 80)

    for name, glyph in glyphs.items():
        glyph.recalcBounds(None)
        advance = metrics[name][0]
        metrics[name] = (advance, getattr(glyph, "xMin", 0))

    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=880, descent=-220, lineGap=0)
    builder.setupNameTable(
        {
            "familyName": "Gantry Variable",
            "styleName": "Regular",
            "uniqueFontIdentifier": "GantryVariableShift2026",
            "fullName": "Gantry Variable Shift",
            "psName": "GantryVariableShift",
            "version": "Version 1.000",
        }
    )
    weight_class = 300 if weight_scale < 1 else (900 if weight_scale > 1 else 400)
    width_class = 3 if width_scale < 1 else (7 if width_scale > 1 else 5)
    builder.setupOS2(
        sTypoAscender=880,
        sTypoDescender=-220,
        sTypoLineGap=0,
        usWinAscent=880,
        usWinDescent=220,
        usWeightClass=weight_class,
        usWidthClass=width_class,
        sxHeight=520,
        sCapHeight=700,
    )
    builder.setupPost(keepGlyphNames=True)
    builder.setupMaxp()
    builder.save(path)


WORK.mkdir(parents=True, exist_ok=True)
widths = [(75, 0.75, "c"), (100, 1.0, "n"), (125, 1.25, "x")]
weights = [(300, 0.992, "l"), (400, 1.0, "r"), (900, 1.03, "b")]

masters: list[tuple[Path, float, float]] = []
for width_value, width_scale, width_code in widths:
    for weight_value, weight_scale, weight_code in weights:
        path = WORK / f"master-{width_code}-{weight_code}.ttf"
        make_master(path, width_scale, weight_scale)
        masters.append((path, width_value, weight_value))

designspace = DesignSpaceDocument()
for tag, minimum, default, maximum, name in [
    ("wdth", 75, 100, 125, "Width"),
    ("wght", 300, 400, 900, "Weight"),
]:
    axis = AxisDescriptor()
    axis.tag = tag
    axis.name = name
    axis.minimum = minimum
    axis.default = default
    axis.maximum = maximum
    designspace.addAxis(axis)

for path, width_value, weight_value in masters:
    descriptor = SourceDescriptor()
    descriptor.path = str(path)
    descriptor.font = TTFont(path)
    descriptor.location = {"Width": width_value, "Weight": weight_value}
    designspace.addSource(descriptor)

variable_font, _, _ = build(designspace)
uncompressed = WORK / "gantry-var.ttf"
variable_font.save(uncompressed)
OUTPUT.parent.mkdir(parents=True, exist_ok=True)
compress(str(uncompressed), str(OUTPUT))

check = TTFont(OUTPUT)
axes = [
    {
        "tag": axis.axisTag,
        "min": axis.minValue,
        "default": axis.defaultValue,
        "max": axis.maxValue,
    }
    for axis in check["fvar"].axes
]
manifest = {
    "schema": "gantry-variable-font/v1",
    "file": "/assets/gantry-var.woff2",
    "bytes": OUTPUT.stat().st_size,
    "family": "Gantry Variable",
    "axes": axes,
    "chars": len(chars),
    "glyphs": len(glyph_order),
    "source": "NotoSansCJKsc-Regular localized outline master",
}
MANIFEST.parent.mkdir(parents=True, exist_ok=True)
MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"font: {OUTPUT} ({OUTPUT.stat().st_size} bytes, {len(glyph_order)} glyphs)")
