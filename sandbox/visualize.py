"""地物连通拓扑诊断视图与结果快照持久化（仅依赖 Pillow）。"""

from __future__ import annotations

import json

import numpy as np
from PIL import Image, ImageDraw

from .constants import CLASS_RGB


SEAM_COLOR = (255, 255, 0)
REPAIR_COLOR = (255, 255, 255)
COMPONENT_OUTLINE = (30, 30, 30)


def _json_default(obj):
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"不可序列化的类型: {type(obj)!r}")


def colorize(cat: np.ndarray, scale: int = 6) -> Image.Image:
    """把类别栅格上色并按整数倍放大，便于肉眼检查。"""
    h, w = cat.shape
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    for class_id, color in CLASS_RGB.items():
        rgb[cat == class_id] = color
    img = Image.fromarray(rgb, "RGB")
    return img.resize((w * scale, h * scale), Image.NEAREST)


def overlay_seams(img: Image.Image, seam_report: dict, scale: int) -> Image.Image:
    out = img.copy()
    draw = ImageDraw.Draw(out)
    for col in seam_report["seam_columns"]:
        x = col * scale
        draw.line([(x, 0), (x, out.height)], fill=SEAM_COLOR, width=2)
    for row in seam_report["seam_rows"]:
        y = row * scale
        draw.line([(0, y), (out.width, y)], fill=SEAM_COLOR, width=2)
    return out


def overlay_components(img: Image.Image, labels: np.ndarray, scale: int) -> Image.Image:
    """在每个分量质心标注分量编号，并勾出分量边界。"""
    out = img.copy()
    draw = ImageDraw.Draw(out)
    comp_ids = sorted(int(v) for v in np.unique(labels) if v != 0)
    for comp_id in comp_ids:
        ys, xs = np.where(labels == comp_id)
        cy, cx = int(ys.mean()) * scale, int(xs.mean()) * scale
        draw.text((cx - 6, cy - 6), str(comp_id), fill=COMPONENT_OUTLINE)
        minr, maxr = int(ys.min()) * scale, (int(ys.max()) + 1) * scale
        minc, maxc = int(xs.min()) * scale, (int(xs.max()) + 1) * scale
        draw.rectangle([minc, minr, maxc - 1, maxr - 1],
                       outline=COMPONENT_OUTLINE, width=1)
    return out


def overlay_repairs(img: Image.Image, repair_records: list, scale: int) -> Image.Image:
    out = img.copy()
    draw = ImageDraw.Draw(out)
    for record in repair_records:
        r0, c0, r1, c1 = record["bbox"]
        draw.rectangle(
            [c0 * scale, r0 * scale, c1 * scale - 1, r1 * scale - 1],
            outline=REPAIR_COLOR, width=2,
        )
    return out


def build_snapshot(cat, seam_report, labels, repair_records, scale=6):
    base = colorize(cat, scale)
    with_seams = overlay_seams(base, seam_report, scale)
    with_components = overlay_components(with_seams, labels, scale)
    with_repairs = overlay_repairs(with_components, repair_records, scale)
    return {
        "base": base,
        "seams": with_seams,
        "components": with_components,
        "repairs": with_repairs,
    }


def save_snapshots(result, output_dir: str, scale: int = 6) -> dict:
    """保存修复前后对比快照与完整 JSON 结果，返回文件路径表。"""
    import os

    os.makedirs(output_dir, exist_ok=True)
    before = build_snapshot(
        result.cat_grid, result.seam_report, result.labels, [], scale
    )
    from .graph import label_components
    repaired_labels, _ = label_components(result.repaired_cat)
    after = build_snapshot(
        result.repaired_cat, result.seam_report, repaired_labels,
        result.repair_records, scale
    )

    paths = {}
    for name, img in before.items():
        path = os.path.join(output_dir, f"before_{name}.png")
        img.save(path)
        paths[f"before_{name}"] = path
    for name, img in after.items():
        path = os.path.join(output_dir, f"after_{name}.png")
        img.save(path)
        paths[f"after_{name}"] = path

    json_path = os.path.join(output_dir, "report.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(export_report(result), fh, ensure_ascii=False, indent=2,
                  default=_json_default)
    paths["report_json"] = json_path
    return paths


def export_report(result) -> dict:
    return {
        "seed": result.sample.seed,
        "grid": [result.sample.width, result.sample.height],
        "corrections": [c.to_dict() for c in result.corrections],
        "seams": result.seam_report,
        "components": result.component_table,
        "edges": result.edge_table,
        "candidates": [c.to_dict() for c in result.candidates],
        "ground_truth_match": result.match_report,
        "repairs": result.repair_records,
        "repair_summary": result.repair_summary,
        "verification": result.verify_report,
        "rerun_sections": result.rerun_sections,
        "key_regions": [
            {
                "region_id": r.region_id,
                "class_id": r.class_id,
                "bbox": list(r.bbox),
                "area": r.area,
                "seeds": [list(s) for s in r.seeds],
            }
            for r in result.sample.key_regions
        ],
        "injected_defects": [
            {
                "defect_id": d.defect_id,
                "kind": d.kind,
                "bbox": list(d.bbox),
                "center": list(d.center),
                "seam_index": d.seam_index,
            }
            for d in result.sample.defects
        ],
    }
