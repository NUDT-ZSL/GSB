from __future__ import annotations

import csv
import html
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .schema import ensure_dir, write_json


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/ubuntu/Ubuntu-Bold.ttf" if bold else "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_view_overlay(
    view_report: dict[str, Any],
    seam_metrics: list[dict[str, Any]],
    view_data: dict[str, Any],
    output_path: str | Path,
    *,
    label_limit: int = 15,
) -> list[dict[str, Any]]:
    camera = view_data["camera"]
    width, height = int(camera["width"]), int(camera["height"])
    image = Image.fromarray(np.asarray(view_data["composite_rgb"], dtype=np.uint8), mode="RGB")
    draw = ImageDraw.Draw(image)
    font = _load_font(13)
    header_font = _load_font(15, bold=True)
    small_font = _load_font(11)

    for metric in seam_metrics:
        if not metric.get("in_frame"):
            continue
        segment = metric["segment"]["camera"]
        points = [(float(segment[0][0]), float(segment[0][1])), (float(segment[1][0]), float(segment[1][1]))]
        draw.line(points, fill=(0, 218, 255), width=1)

    findings = view_report.get("findings", [])
    legend: list[dict[str, Any]] = []
    for marker, finding in enumerate(findings, start=1):
        segment = finding["segment"]["camera"]
        points = [(float(segment[0][0]), float(segment[0][1])), (float(segment[1][0]), float(segment[1][1]))]
        midpoint = finding["position"]["camera_midpoint"]
        mid_x, mid_y = float(midpoint[0]), float(midpoint[1])
        draw.line(points, fill=(255, 36, 36), width=2)
        radius = 4 if width >= 640 else 2
        draw.ellipse([mid_x - radius, mid_y - radius, mid_x + radius, mid_y + radius], fill=(255, 0, 0), outline=(255, 230, 0), width=1)
        legend.append(
            {
                "marker": marker,
                "labeled": marker <= label_limit,
                "seam_id": finding["seam_id"],
                "block_ids": finding["block_ids"],
                "color_delta": finding["color_delta"],
                "density_delta": finding["density_delta"],
                "camera_midpoint": finding["position"]["camera_midpoint"],
            }
        )

    for marker, finding in enumerate(findings[:label_limit], start=1):
        midpoint = finding["position"]["camera_midpoint"]
        mid_x, mid_y = float(midpoint[0]), float(midpoint[1])
        block_label = "|".join(finding["block_ids"])
        label = f"#{marker} {block_label} dC={finding['color_delta']:.1f} dD={finding['density_delta']:.2f}"
        text_box = draw.textbbox((0, 0), label, font=font)
        text_width = int(text_box[2] - text_box[0])
        text_height = int(text_box[3] - text_box[1])
        label_x = min(max(mid_x + 12.0, 6.0), max(6.0, width - text_width - 16.0))
        label_y = min(max(mid_y - text_height - 18.0, 42.0), max(42.0, height - text_height - 12.0))
        draw.line([(mid_x, mid_y), (label_x + 6.0, label_y + text_height / 2.0)], fill=(255, 230, 0), width=1)
        draw.rectangle(
            [label_x - 5, label_y - 4, label_x + text_width + 9, label_y + text_height + 7],
            fill=(24, 0, 0),
            outline=(255, 230, 0),
        )
        draw.text((label_x, label_y), label, fill=(255, 235, 0), font=font)

    header = (
        f"{view_report['view_id'].upper()} review | violations={view_report['violation_count']} "
        f"| thresholds dC>={view_report['thresholds']['color_delta']:.0f} dD>={view_report['thresholds']['density_delta']:.2f} "
        f"| top {min(label_limit, len(findings))} labeled"
    )
    header_box = draw.textbbox((0, 0), header, font=header_font)
    header_width = int(header_box[2] - header_box[0]) + 24
    header_height = int(header_box[3] - header_box[1]) + 14
    draw.rectangle([4, 4, 4 + header_width, 4 + header_height], fill=(12, 18, 24))
    draw.text((12, 8), header, fill=(255, 255, 255), font=header_font)
    footer = "Cyan: all block seams | Red: over-tolerance seams/markers | Full block list: review_<view>.findings.csv"
    footer_box = draw.textbbox((0, 0), footer, font=small_font)
    footer_width = int(footer_box[2] - footer_box[0]) + 16
    footer_height = int(footer_box[3] - footer_box[1]) + 10
    if height >= 80:
        draw.rectangle([4, height - footer_height - 4, 4 + footer_width, height - 4], fill=(12, 18, 24))
        draw.text((12, height - footer_height), footer, fill=(210, 235, 255), font=small_font)

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG", optimize=True)
    write_json(
        target.with_suffix(".legend.json"),
        {"view_id": view_report["view_id"], "label_limit": label_limit, "markers": legend},
    )
    csv_path = target.with_suffix(".findings.csv")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "marker",
                "seam_id",
                "block_ids",
                "color_delta",
                "density_delta",
                "camera_midpoint_x",
                "camera_midpoint_y",
                "over_color",
                "over_density",
            ],
        )
        writer.writeheader()
        for marker, finding in enumerate(findings, start=1):
            writer.writerow(
                {
                    "marker": marker,
                    "seam_id": finding["seam_id"],
                    "block_ids": "|".join(finding["block_ids"]),
                    "color_delta": round(float(finding["color_delta"]), 6),
                    "density_delta": round(float(finding["density_delta"]), 6),
                    "camera_midpoint_x": round(float(finding["position"]["camera_midpoint"][0]), 3),
                    "camera_midpoint_y": round(float(finding["position"]["camera_midpoint"][1]), 3),
                    "over_color": finding["over_color"],
                    "over_density": finding["over_density"],
                }
            )
    return legend


def create_review_contact_sheet(overlay_paths: list[str | Path], output_path: str | Path, thumb_width: int = 520) -> Path:
    images = [Image.open(path).convert("RGB") for path in overlay_paths]
    thumbs = []
    for image in images:
        scale = thumb_width / image.width
        thumbs.append(image.resize((thumb_width, max(1, int(image.height * scale))), Image.Resampling.LANCZOS))
    columns = 2
    rows = max(1, (len(thumbs) + columns - 1) // columns)
    cell_height = max(image.height for image in thumbs)
    sheet = Image.new("RGB", (columns * thumb_width, rows * cell_height), (245, 247, 249))
    for index, thumb in enumerate(thumbs):
        row, col = divmod(index, columns)
        sheet.paste(thumb, (col * thumb_width, row * cell_height))
    target = ensure_dir(Path(output_path).parent) / Path(output_path).name
    sheet.save(target, format="PNG", optimize=True)
    return target


def write_review_html(report: dict[str, Any], overlay_files: dict[str, str], output_path: str | Path) -> Path:
    rows_html = []
    for view in report["views"]:
        view_id = view["view_id"]
        image_rel = overlay_files.get(view_id, "")
        csv_rel = f"overlays/review_{view_id}.findings.csv"
        finding_rows = []
        for finding in view["findings"][:100]:
            blocks = ", ".join(finding["block_ids"])
            finding_rows.append(
                "<tr>"
                f"<td>{html.escape(finding['seam_id'])}</td>"
                f"<td>{html.escape(blocks)}</td>"
                f"<td>{finding['color_delta']:.3f}</td>"
                f"<td>{finding['density_delta']:.3f}</td>"
                f"<td>({finding['position']['camera_midpoint'][0]:.1f}, {finding['position']['camera_midpoint'][1]:.1f})</td>"
                "</tr>"
            )
        if not finding_rows:
            finding_rows.append('<tr><td colspan="5">无超差接缝</td></tr>')
        rows_html.append(
            f"""
            <section class="view">
              <h2>{html.escape(view.get('view_name', view_id))} <code>{html.escape(view_id)}</code></h2>
              <p>超差接缝：{view['violation_count']}；最大颜色差：{view['max_color_delta']:.3f}；最大密度差：{view['max_density_delta']:.3f}；
                 <a href="{html.escape(csv_rel)}">下载完整差异 CSV</a></p>
              <img src="{html.escape(image_rel)}" alt="{html.escape(view_id)} review overlay" />
              <table><thead><tr><th>接缝</th><th>纹理块</th><th>颜色差</th><th>密度差</th><th>相机坐标</th></tr></thead>
              <tbody>{''.join(finding_rows)}</tbody></table>
            </section>
            """
        )
    html_text = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8" />
<title>{html.escape(report.get('scheme_id', 'garden-texture'))} 多视角重投影核对</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans CJK SC",sans-serif;margin:24px;background:#f5f7f9;color:#17202a}}
h1{{font-size:22px}} h2{{font-size:18px}}
.view{{background:#fff;border:1px solid #d8dee6;border-radius:10px;padding:16px;margin:18px 0;overflow:auto}}
img{{max-width:100%;border:1px solid #b8c2cc;border-radius:6px;background:#e8eef3}}
table{{border-collapse:collapse;margin-top:12px;font-size:13px}}
th,td{{border:1px solid #cfd8e3;padding:6px 8px;text-align:left}}
th{{background:#eef3f8}} code{{background:#eef3f8;padding:2px 5px;border-radius:4px}}
a{{color:#0b5cad}}
</style></head><body>
<h1>园林纹理多视角重投影可视核对</h1>
<p>方案编号：<code>{html.escape(str(report.get('scheme_id', '')))}</code>；种子：<code>{report.get('seed', '')}</code>；
总超差接缝：<strong>{report.get('total_violations', 0)}</strong>；判定：<strong>{'通过' if report.get('passed') else '存在超差'}</strong>。</p>
{''.join(rows_html)}
</body></html>
"""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html_text, encoding="utf-8")
    return target
