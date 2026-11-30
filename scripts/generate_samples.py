"""Generate the deterministic synthetic academic-paper sample corpus."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = ROOT / "samples" / "demo_paper"
PAGE_WIDTH, PAGE_HEIGHT = 1000, 1400
TEXT_COLOR = (25, 25, 25)
LINE_COLOR = (0, 0, 0)
BACKGROUND = (255, 255, 255)


@dataclass
class Merge:
    row: int
    col: int
    rowspan: int
    colspan: int
    text: str = ""


@dataclass
class TableSpec:
    name: str
    rows: list[int]
    cols: list[int]
    merges: list[Merge]
    texts: dict[tuple[int, int], str]
    missing_lines: set[tuple[str, int]]
    header_rows: int


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default(size=size)


class PageBuilder:
    def __init__(self, page_number: int, quality: str) -> None:
        self.page_number = page_number
        self.quality = quality
        self.image = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT), BACKGROUND)
        self.draw = ImageDraw.Draw(self.image)
        self.lines: list[dict[str, Any]] = []
        self.captions: list[dict[str, Any]] = []
        self.tables: list[dict[str, Any]] = []
        self.figures: list[dict[str, Any]] = []
        self._line_number = 0

    def text(
        self,
        value: str,
        x: int,
        y: int,
        *,
        font_size: int = 18,
        bold: bool = False,
        center: tuple[int, int] | None = None,
        max_width: int | None = None,
    ) -> list[int]:
        font = _font(font_size, bold)
        draw_x, draw_y = x, y
        if center is not None:
            draw_x = int(center[0] - self.draw.textlength(value, font=font) / 2)
            draw_y = int(center[1] - font_size * 0.62)
        if max_width is not None:
            while self.draw.textlength(value, font=font) > max_width and font_size > 9:
                font_size -= 1
                font = _font(font_size, bold)
                if center is not None:
                    draw_x = int(center[0] - self.draw.textlength(value, font=font) / 2)
                    draw_y = int(center[1] - font_size * 0.62)
        self.draw.text((draw_x, draw_y), value, font=font, fill=TEXT_COLOR)
        bbox = self.draw.textbbox((draw_x, draw_y), value, font=font)
        self._line_number += 1
        line = {
            "id": f"p{self.page_number}_line_{self._line_number:03d}",
            "text": value,
            "bbox": [int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])],
            "confidence": 0.99,
        }
        self.lines.append(line)
        return line["bbox"]

    def caption(self, caption_id: str, kind: str, value: str, x: int, y: int) -> dict[str, Any]:
        bbox = self.text(value, x, y, font_size=18, bold=True)
        item = {
            "id": caption_id,
            "type": kind,
            "text": value,
            "bbox": bbox,
            "confidence": 0.995,
            "label": _caption_label(value),
        }
        self.captions.append(item)
        return item

    def table(self, spec: TableSpec, x_offset: int = 0) -> dict[str, Any]:
        cols = [value + x_offset for value in spec.cols]
        rows = spec.rows
        cover: dict[tuple[int, int], Merge] = {}
        for merge in spec.merges:
            for row in range(merge.row, merge.row + merge.rowspan):
                for col in range(merge.col, merge.col + merge.colspan):
                    cover[(row, col)] = merge

        for row in range(len(rows) - 1):
            for col in range(len(cols) - 1):
                if (row, col) in cover and cover[(row, col)].row != row:
                    continue
                if (row, col) in cover and cover[(row, col)].col != col:
                    continue
                value = spec.texts.get((row, col), "")
                if not value:
                    continue
                merge = cover.get((row, col))
                rowspan = merge.rowspan if merge else 1
                colspan = merge.colspan if merge else 1
                x0, x1 = cols[col], cols[col + colspan]
                y0, y1 = rows[row], rows[row + rowspan]
                self.text(
                    value,
                    x0,
                    y0,
                    font_size=16,
                    center=((x0 + x1) // 2, (y0 + y1) // 2),
                    max_width=max(20, x1 - x0 - 16),
                )

        line_width = 2
        for boundary in range(1, len(rows) - 1):
            if ("h", boundary) in spec.missing_lines:
                continue
            col = 0
            while col < len(cols) - 1:
                merge = _covering_row_boundary(cover, boundary, col)
                if merge is not None:
                    col = merge.col + merge.colspan
                    continue
                x0 = cols[col]
                run_end = col + 1
                while run_end < len(cols) - 1 and _covering_row_boundary(cover, boundary, run_end) is None:
                    run_end += 1
                x1 = cols[run_end]
                self.draw.line((x0, rows[boundary], x1, rows[boundary]), fill=LINE_COLOR, width=line_width)
                col = run_end
        for boundary in range(1, len(cols) - 1):
            if ("v", boundary) in spec.missing_lines:
                continue
            row = 0
            while row < len(rows) - 1:
                merge = _covering_col_boundary(cover, boundary, row)
                if merge is not None:
                    row = merge.row + merge.rowspan
                    continue
                y0 = rows[row]
                run_end = row + 1
                while run_end < len(rows) - 1 and _covering_col_boundary(cover, boundary, run_end) is None:
                    run_end += 1
                y1 = rows[run_end]
                self.draw.line((cols[boundary], y0, cols[boundary], y1), fill=LINE_COLOR, width=line_width)
                row = run_end
        self.draw.rectangle((cols[0], rows[0], cols[-1], rows[-1]), outline=LINE_COLOR, width=line_width)

        table_truth = {
            "table_id": spec.name,
            "bbox": [cols[0], rows[0], cols[-1], rows[-1]],
            "n_rows": len(rows) - 1,
            "n_cols": len(cols) - 1,
            "header_rows": spec.header_rows,
            "row_boundaries": rows,
            "col_boundaries": cols,
            "structure_method": "inferred" if spec.missing_lines else "detected",
            "cells": _truth_cells(spec, cols, rows, cover),
        }
        self.tables.append(table_truth)
        return table_truth

    def figure(
        self,
        figure_id: str,
        box: tuple[int, int, int, int],
        title: str,
        labels: Iterable[str],
    ) -> dict[str, Any]:
        x0, y0, x1, y1 = box
        self.draw.rectangle(box, outline=LINE_COLOR, width=2)
        self.text(title, x0, y0 + 20, font_size=20, bold=True, center=((x0 + x1) // 2, y0 + 42))
        box_width = 120
        gap = (x1 - x0 - 2 * 40 - 3 * box_width) // 2
        start_x = x0 + 40
        center_y = (y0 + y1) // 2
        label_list = list(labels)
        for index in range(3):
            left = start_x + index * (box_width + gap)
            right = left + box_width
            top = center_y - 34
            bottom = center_y + 34
            self.draw.rounded_rectangle((left, top, right, bottom), radius=9, outline=LINE_COLOR, width=2)
            if index < len(label_list):
                self.text(label_list[index], left, top, font_size=15, center=((left + right) // 2, center_y))
            if index < 2:
                arrow_x0 = right + 12
                arrow_x1 = right + gap - 12
                self.draw.line((arrow_x0, center_y, arrow_x1, center_y), fill=LINE_COLOR, width=2)
                self.draw.polygon(
                    [(arrow_x1, center_y), (arrow_x1 - 8, center_y - 5), (arrow_x1 - 8, center_y + 5)],
                    fill=LINE_COLOR,
                )
        self.draw.ellipse((x1 - 105, y1 - 105, x1 - 35, y1 - 35), outline=LINE_COLOR, width=2)
        self.text("Attention", x1 - 105, y1 - 105, font_size=12, center=((x1 - 70), (y1 - 70)))
        figure = {
            "figure_id": figure_id,
            "bbox": [x0, y0, x1, y1],
        }
        self.figures.append(figure)
        return figure

    def save(self, path: Path, jpeg_quality: int | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if jpeg_quality is None:
            self.image.save(path, format="PNG", optimize=False)
        else:
            self.image.save(path, format="JPEG", quality=jpeg_quality, subsampling=2)


def _covering_row_boundary(
    cover: dict[tuple[int, int], Merge], boundary: int, col: int
) -> Merge | None:
    merge = cover.get((boundary - 1, col))
    if merge and merge.row < boundary < merge.row + merge.rowspan:
        return merge
    return None


def _covering_col_boundary(
    cover: dict[tuple[int, int], Merge], boundary: int, row: int
) -> Merge | None:
    merge = cover.get((row, boundary - 1))
    if merge and merge.col < boundary < merge.col + merge.colspan:
        return merge
    return None


def _truth_cells(
    spec: TableSpec,
    cols: list[int],
    rows: list[int],
    cover: dict[tuple[int, int], Merge],
) -> list[dict[str, Any]]:
    cells = []
    for row in range(len(rows) - 1):
        for col in range(len(cols) - 1):
            merge = cover.get((row, col))
            if merge and (merge.row != row or merge.col != col):
                continue
            rowspan = merge.rowspan if merge else 1
            colspan = merge.colspan if merge else 1
            cells.append(
                {
                    "row": row,
                    "col": col,
                    "rowspan": rowspan,
                    "colspan": colspan,
                    "bbox": [cols[col], rows[row], cols[col + colspan], rows[row + rowspan]],
                    "text": spec.texts.get((row, col), ""),
                }
            )
    return cells


def _caption_label(text: str) -> str | None:
    import re

    match = re.search(r"(?i)\b(?:table|figure|fig\.?)\s*([A-Z]?\d+)", text)
    return match.group(1) if match else None


def table_one_spec() -> TableSpec:
    rows = [620, 660, 700, 740, 785, 830, 875, 920, 965, 1010, 1055]
    cols = [120, 300, 470, 650, 880]
    merges = [
        Merge(0, 0, 1, 4, "Table 1: Ablation study results"),
        Merge(1, 0, 1, 2, "Training setup"),
        Merge(1, 2, 1, 2, "Evaluation metrics"),
        Merge(3, 0, 2, 1, "Group A"),
        Merge(5, 0, 2, 1, "Group B"),
    ]
    texts = {
        (0, 0): "Table 1: Ablation study results",
        (1, 0): "Training setup",
        (1, 2): "Evaluation metrics",
        (2, 0): "Model",
        (2, 1): "Params (M)",
        (2, 2): "Accuracy (%)",
        (2, 3): "Latency (ms)",
        (3, 0): "Group A",
        (3, 1): "Small",
        (3, 2): "80.1",
        (3, 3): "12.4",
        (4, 1): "Large",
        (4, 2): "81.7",
        (4, 3): "15.8",
        (5, 0): "Group B",
        (5, 1): "Small",
        (5, 2): "82.3",
        (5, 3): "13.1",
        (6, 1): "Large",
        (6, 2): "83.0",
        (6, 3): "17.2",
        (7, 0): "Baseline",
        (7, 1): "Base",
        (7, 2): "78.4",
        (7, 3): "10.5",
        (8, 0): "Ours-small",
        (8, 1): "Small",
        (8, 2): "84.2",
        (8, 3): "11.7",
        (9, 0): "Ours-large",
        (9, 1): "Large",
        (9, 2): "85.1",
        (9, 3): "16.9",
    }
    return TableSpec("page_001_table_1", rows, cols, merges, texts, {("h", 9)}, 3)


def continuation_one_spec(page: int, rows: list[int]) -> TableSpec:
    cols = [120, 300, 470, 650, 880]
    data_values = {
        1: [("Base", "79.2", "10.9"), ("Small", "83.8", "12.2"), ("Large", "84.6", "16.1")],
        2: [("Base", "80.0", "11.0"), ("Small", "84.9", "12.8"), ("Large", "85.4", "17.0")],
        3: [("Base", "80.4", "11.2"), ("Small", "85.2", "13.0"), ("Large", "85.7", "17.4")],
    }[page]
    texts = {
        (0, 0): f"Table 1 (continued): page {page}",
        (1, 0): "Model",
        (1, 1): "Params (M)",
        (1, 2): "Accuracy (%)",
        (1, 3): "Latency (ms)",
    }
    prefix = {1: "Variant-A", 2: "Variant-B", 3: "Variant-C"}[page]
    for index, (param, accuracy, latency) in enumerate(data_values, start=2):
        texts[(index, 0)] = prefix if index == 2 else "Ablation"
        texts[(index, 1)] = param
        texts[(index, 2)] = accuracy
        texts[(index, 3)] = latency
    return TableSpec(
        f"page_{page:03d}_table_1",
        rows,
        cols,
        [Merge(0, 0, 1, 4, texts[(0, 0)])],
        texts,
        set(),
        2,
    )


def table_two_spec(page: int) -> TableSpec:
    if page == 2:
        rows = [545, 585, 625, 665, 705, 745]
        cols = [140, 300, 520, 720, 860]
        texts = {
            (0, 0): "Dataset",
            (0, 1): "Samples",
            (0, 2): "Metric",
            (0, 3): "Score",
            (1, 0): "Alpha",
            (1, 1): "1200",
            (1, 2): "Accuracy",
            (1, 3): "0.91",
            (2, 0): "Beta",
            (2, 1): "980",
            (2, 2): "F1",
            (2, 3): "0.88",
            (3, 0): "Gamma",
            (3, 1): "1540",
            (3, 2): "Accuracy",
            (3, 3): "0.93",
            (4, 0): "Delta",
            (4, 1): "760",
            (4, 2): "F1",
            (4, 3): "0.86",
        }
        return TableSpec("page_002_table_2", rows, cols, [], texts, set(), 1)
    rows = [470, 510, 550, 590, 630, 670]
    cols = [150, 310, 500, 690, 850]
    texts = {
        (0, 0): "Split",
        (0, 1): "Images",
        (0, 2): "Resolution",
        (0, 3): "F1",
        (1, 0): "Train",
        (1, 1): "3200",
        (1, 2): "512x512",
        (1, 3): "0.84",
        (2, 0): "Val",
        (2, 1): "800",
        (2, 2): "512x512",
        (2, 3): "0.83",
        (3, 0): "Test-A",
        (3, 1): "600",
        (3, 2): "640x640",
        (3, 3): "0.82",
        (4, 0): "Test-B",
        (4, 1): "620",
        (4, 2): "640x640",
        (4, 3): "0.81",
    }
    return TableSpec("page_003_table_2", rows, cols, [], texts, set(), 1)


def build_page_one() -> PageBuilder:
    page = PageBuilder(1, "original")
    page.text("3 Results and Discussion", 80, 52, font_size=24, bold=True)
    page.text("Table 1 reports ablation results across model sizes.", 80, 105)
    page.text("As shown in Figure 1, the encoder and decoder share attention.", 80, 140)
    page.figure("figure_1", (160, 190, 840, 500), "Shared attention encoder-decoder", ["Encoder", "Fusion", "Decoder"])
    page.caption("caption_fig_1", "figure", "Figure 1. Shared attention architecture.", 250, 520)
    page.caption("caption_tab_1", "table", "Table 1. Ablation results on three benchmarks.", 220, 575)
    page.table(table_one_spec())
    page.text("The gains in Table 1 and Figure 1 are consistent across seeds.", 80, 1090)
    page.text("Page 1", 455, 1350, font_size=14)
    return page


def build_page_two() -> PageBuilder:
    page = PageBuilder(2, "original")
    page.caption(
        "caption_tab_1_cont_p2",
        "table",
        "Table 1 (continued). Ablation results on three benchmarks.",
        175,
        48,
    )
    page.table(continuation_one_spec(2, [95, 140, 180, 225, 270, 315, 360, 405]))
    page.text("Table 1 continued to improve as the parameter budget increased.", 80, 450)
    page.caption("caption_tab_2", "table", "Table 2. Dataset statistics and scores.", 245, 505)
    page.table(table_two_spec(2))
    page.text("Table 2 reports the benchmark statistics for each dataset.", 80, 800)
    page.text("Figure 2 illustrates the proposed architecture in deployment.", 80, 840)
    page.figure("figure_2", (180, 875, 820, 1125), "Efficient inference pipeline", ["Embed", "Route", "Decode"])
    page.caption("caption_fig_2", "figure", "Figure 2. Efficient deployment architecture.", 270, 1140)
    page.text("Page 2", 455, 1350, font_size=14)
    return page


def build_page_three() -> PageBuilder:
    page = PageBuilder(3, "original")
    page.caption(
        "caption_tab_1_cont_p3",
        "table",
        "Table 1 (continued). Ablation results on three benchmarks.",
        175,
        48,
    )
    page.table(continuation_one_spec(3, [95, 135, 175, 215, 255, 295, 335]))
    page.text("Table 1 confirms the trend across all ablation groups.", 80, 380)
    page.caption("caption_tab_2_cont", "table", "Table 2 (continued). Dataset statistics and scores.", 195, 430)
    page.table(table_two_spec(3))
    page.text("Table 2 lists image statistics for each data split.", 80, 705)
    page.text("Figure 3 compares convergence for both architecture variants.", 80, 735)
    page.figure("figure_3", (160, 780, 840, 1010), "Convergence comparison", ["Variant A", "Validation", "Variant B"])
    page.caption("caption_fig_3", "figure", "Figure 3. Convergence comparison across variants.", 255, 1025)
    page.text("Page 3", 455, 1350, font_size=14)
    return page


def build_ground_truth(pages: list[PageBuilder]) -> dict[str, Any]:
    page_truth = []
    for page in pages:
        page_truth.append(
            {
                "logical_page_id": f"page_{page.page_number:03d}",
                "sequence": page.page_number,
                "regions": [
                    {"kind": "figure", "bbox": figure["bbox"]}
                    for figure in page.figures
                ]
                + [
                    {"kind": "table", "bbox": table["bbox"]}
                    for table in page.tables
                ],
                "tables": page.tables,
            }
        )
    table_one_segments = ["page_001_table_1", "page_002_table_1", "page_003_table_1"]
    return {
        "paper_id": "demo_paper",
        "pages": page_truth,
        "logical_groups": [
            {"label": "1", "tables": table_one_segments},
            {"label": "2", "tables": ["page_002_table_2"]},
            {"label": "2", "tables": ["page_003_table_2"]},
        ],
        "truth_continuations": [
            {
                "from_table": "page_001_table_1",
                "to_table": "page_002_table_1",
                "accepted": True,
            },
            {
                "from_table": "page_002_table_1",
                "to_table": "page_003_table_1",
                "accepted": True,
            },
            {
                "from_table": "page_002_table_2",
                "to_table": "page_003_table_2",
                "accepted": False,
            },
        ],
    }


def write_manifest() -> None:
    entries = []
    for page_number in (1, 2, 3):
        stem = f"page_{page_number:03d}"
        for quality, suffix, extension in (
            ("original", "", "png"),
            ("q45", "_q45", "jpg"),
            ("q85", "_q85", "jpg"),
        ):
            entries.append(
                {
                    "sample_id": f"{stem}{suffix}",
                    "page_id": f"{stem}{suffix}",
                    "logical_page_id": stem,
                    "sequence": page_number,
                    "quality": quality,
                    "paper_id": "demo_paper",
                    "image": f"pages/{stem}{suffix}.{extension}",
                    "ocr": f"ocr/{stem}.json",
                    "captions": f"captions/{stem}.json",
                }
            )
    manifest = {
        "paper_id": "demo_paper",
        "description": "Synthetic scanned-paper pages with a three-page merged table and two figures.",
        "pages": entries,
    }
    (SAMPLE_ROOT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    if SAMPLE_ROOT.exists():
        shutil.rmtree(SAMPLE_ROOT)
    (SAMPLE_ROOT / "pages").mkdir(parents=True)
    (SAMPLE_ROOT / "ocr").mkdir(parents=True)
    (SAMPLE_ROOT / "captions").mkdir(parents=True)

    pages = [build_page_one(), build_page_two(), build_page_three()]
    for page in pages:
        stem = f"page_{page.page_number:03d}"
        page.save(SAMPLE_ROOT / "pages" / f"{stem}.png")
        page.save(SAMPLE_ROOT / "pages" / f"{stem}_q45.jpg", jpeg_quality=45)
        page.save(SAMPLE_ROOT / "pages" / f"{stem}_q85.jpg", jpeg_quality=85)
        (SAMPLE_ROOT / "ocr" / f"{stem}.json").write_text(
            json.dumps(
                {
                    "page": {"width": PAGE_WIDTH, "height": PAGE_HEIGHT},
                    "lines": page.lines,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (SAMPLE_ROOT / "captions" / f"{stem}.json").write_text(
            json.dumps(
                {
                    "page_id": stem,
                    "candidates": page.captions,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    write_manifest()
    (SAMPLE_ROOT / "ground_truth.json").write_text(
        json.dumps(build_ground_truth(pages), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Generated synthetic sample corpus at {SAMPLE_ROOT}")


if __name__ == "__main__":
    main()
