"""检测置信度空间分布栅格：分块均值/低置信块统计，
标记靠近图像边缘与判为模糊的区块，输出 CSV、NPY 与热力 PNG。"""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import Config
from .detector import FieldDetection


def _confidence_color(mean_conf: float) -> tuple[int, int, int]:
    value = float(np.clip((mean_conf - 0.45) / 0.55, 0.0, 1.0))
    if value < 0.5:
        t = value / 0.5
        return (
            int(220 + (255 - 220) * t),
            int(70 + (190 - 70) * t),
            int(60 + (60 - 60) * t),
        )
    t = (value - 0.5) / 0.5
    return (
        int(255 + (60 - 255) * t),
        int(190 + (190 - 190) * t),
        int(60 + (90 - 60) * t),
    )


def _load_font(size: int = 11) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def build_block_rows(field: FieldDetection, config: Config) -> list[dict]:
    block_size = config.block_size_px
    rows = (field.height + block_size - 1) // block_size
    cols = (field.width + block_size - 1) // block_size
    stats: dict[tuple[int, int], list[float]] = {}
    low_conf_det_count: dict[tuple[int, int], int] = {}
    for det in field.detections:
        cx, cy = det.centroid
        col = min(cols - 1, int(cx // block_size))
        row = min(rows - 1, int(cy // block_size))
        key = (row, col)
        stats.setdefault(key, []).append(det.det_confidence)
        if det.det_confidence < config.conf_review_min:
            low_conf_det_count[key] = low_conf_det_count.get(key, 0) + 1

    quality_by_key = {(block["row"], block["col"]): block for block in field.block_quality}
    block_rows: list[dict] = []
    grid = np.full((rows, cols), np.nan, dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            quality = quality_by_key.get((row, col), {})
            confs = stats.get((row, col), [])
            mean_conf = float(np.mean(confs)) if confs else None
            if mean_conf is not None:
                grid[row, col] = mean_conf
            is_low_block = mean_conf is not None and mean_conf < config.block_conf_low
            block_rows.append({
                "field_id": field.field_id,
                "block_row": row,
                "block_col": col,
                "x0": quality.get("x0", col * block_size),
                "y0": quality.get("y0", row * block_size),
                "x1": quality.get("x1", min(field.width, (col + 1) * block_size)),
                "y1": quality.get("y1", min(field.height, (row + 1) * block_size)),
                "n_detections": len(confs),
                "mean_confidence": round(mean_conf, 4) if mean_conf is not None else "",
                "n_low_conf_detections": low_conf_det_count.get((row, col), 0),
                "is_low_conf_block": bool(is_low_block),
                "is_edge_block": bool(quality.get("edge", False)),
                "is_blurry_block": bool(quality.get("blurry", False)),
                "is_featureless_block": bool(quality.get("featureless", False)),
                "laplacian_var": quality.get("laplacian_var", ""),
                "gradient_p90": quality.get("gradient_p90", ""),
                "sobel_energy": quality.get("sobel_energy", ""),
            })
    field.confidence_grid = grid  # type: ignore[attr-defined]
    return block_rows


def render_raster_png(field: FieldDetection, block_rows: list[dict], png_path: Path) -> None:
    legend_height = 46
    canvas = Image.new("RGB", (field.width, field.height + legend_height), (255, 255, 255))
    grid_img = Image.new("RGB", (field.width, field.height), (245, 245, 245))
    draw = ImageDraw.Draw(grid_img)
    font = _load_font(10)
    font_small = _load_font(9)

    for row in block_rows:
        x0, y0, x1, y1 = row["x0"], row["y0"], row["x1"], row["y1"]
        mean_conf = row["mean_confidence"]
        if mean_conf == "":
            fill = (232, 232, 232)
        else:
            fill = _confidence_color(float(mean_conf))
        draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=fill, outline=(120, 120, 120), width=1)
        if mean_conf != "":
            label = f"{float(mean_conf):.2f} n={row['n_detections']}"
            draw.text((x0 + 3, y0 + 2), label, fill=(20, 20, 20), font=font_small)
        flags = ""
        if row["is_edge_block"]:
            flags += "E"
        if row["is_blurry_block"]:
            flags += "B"
        if row["is_low_conf_block"]:
            flags += "L"
        if flags:
            draw.text((x1 - 16, y0 + 2), flags, fill=(0, 0, 0), font=font)
        if row["is_edge_block"]:
            draw.rectangle([x0 + 1, y0 + 1, x1 - 2, y1 - 2], outline=(255, 210, 0), width=3)
        if row["is_blurry_block"]:
            draw.rectangle([x0 + 4, y0 + 4, x1 - 5, y1 - 5], outline=(0, 90, 255), width=2)
        if row["is_low_conf_block"] and not row["is_blurry_block"]:
            draw.rectangle([x0 + 7, y0 + 7, x1 - 8, y1 - 8], outline=(220, 0, 0), width=2)

    for det in field.detections:
        cx, cy = det.centroid
        color = (20, 20, 20) if not det.review else (255, 120, 0)
        draw.ellipse([cx - 2.5, cy - 2.5, cx + 2.5, cy + 2.5], fill=color)

    canvas.paste(grid_img, (0, 0))
    legend = ImageDraw.Draw(canvas)
    legend.text(
        (8, field.height + 6),
        f"{field.field_id} confidence raster  "
        "color: red(low) -> green(high);  E=edge block; B=blurry block; L=low-conf block; "
        "dot=individual (orange=review)",
        fill=(20, 20, 20), font=font_small,
    )
    gradient = Image.new("RGB", (120, 12), (255, 255, 255))
    gradient_draw = ImageDraw.Draw(gradient)
    for x in range(120):
        gradient_draw.line([(x, 0), (x, 11)], fill=_confidence_color(0.45 + 0.55 * x / 119))
    canvas.paste(gradient, (8, field.height + 26))
    legend.text((134, field.height + 27), "low confidence", fill=(20, 20, 20), font=font_small)
    legend.text((250, field.height + 27), "high confidence", fill=(20, 20, 20), font=font_small)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(png_path, format="PNG")


def write_confidence_raster(
    field: FieldDetection,
    raster_dir: str | Path,
    config: Config,
) -> dict:
    raster_dir = Path(raster_dir)
    raster_dir.mkdir(parents=True, exist_ok=True)
    block_rows = build_block_rows(field, config)
    csv_path = raster_dir / f"blocks_{field.field_id}.csv"
    columns = [
        "field_id", "block_row", "block_col", "x0", "y0", "x1", "y1",
        "n_detections", "mean_confidence", "n_low_conf_detections",
        "is_low_conf_block", "is_edge_block", "is_blurry_block",
        "is_featureless_block", "laplacian_var", "gradient_p90", "sobel_energy",
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(block_rows)

    npy_path = raster_dir / f"confidence_grid_{field.field_id}.npy"
    grid = np.full(
        ((field.height + config.block_size_px - 1) // config.block_size_px,
         (field.width + config.block_size_px - 1) // config.block_size_px),
        np.nan,
    )
    for row in block_rows:
        if row["mean_confidence"] != "":
            grid[row["block_row"], row["block_col"]] = float(row["mean_confidence"])
    np.save(npy_path, grid)

    png_path = raster_dir / f"confidence_{field.field_id}.png"
    render_raster_png(field, block_rows, png_path)

    low_blocks = [row for row in block_rows if row["is_low_conf_block"]]
    edge_blocks = [row for row in block_rows if row["is_edge_block"]]
    blurry_blocks = [row for row in block_rows if row["is_blurry_block"]]
    return {
        "field_id": field.field_id,
        "blocks_csv": str(csv_path),
        "grid_npy": str(npy_path),
        "raster_png": str(png_path),
        "num_blocks": len(block_rows),
        "blocks_with_detections": sum(1 for row in block_rows if row["n_detections"] > 0),
        "low_conf_block_count": len(low_blocks),
        "edge_block_count": len(edge_blocks),
        "blurry_block_count": len(blurry_blocks),
        "low_conf_blocks": [
            {"row": row["block_row"], "col": row["block_col"],
             "mean_conf": row["mean_confidence"]}
            for row in low_blocks
        ],
        "blurry_blocks": [
            {"row": row["block_row"], "col": row["block_col"]}
            for row in blurry_blocks
        ],
    }
