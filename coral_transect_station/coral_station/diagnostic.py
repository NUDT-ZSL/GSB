"""诊断视图：在测线底图上叠加档位摘要、接缝超阈值标记与样方对索引。"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from .config import Config, ProjectPaths
from .utils import load_json

GRADE_COLORS = {
    "pass": (90, 200, 120),
    "watch": (255, 200, 40),
    "fail": (255, 70, 70),
}
BIN_TINTS = [
    (120, 180, 255), (140, 230, 180), (255, 210, 120), (230, 160, 255),
]


def _scale2(arr: np.ndarray) -> Image.Image:
    image = Image.fromarray(np.rint(np.clip(arr, 0, 1) * 255).astype(np.uint8))
    return image.resize((image.width * 2, image.height * 2), Image.Resampling.NEAREST)


def render_diagnostic(cfg: Config, paths: ProjectPaths, validation: dict,
                      parameters: dict, seams: list[dict],
                      bin_filter: int | None = None,
                      grade_filter: str | None = None) -> None:
    mosaic = np.load(paths.cache_dir / "mosaic_float.npy")
    base = _scale2(mosaic).convert("RGB")
    side_width = 380
    canvas = Image.new("RGB", (base.width + side_width, base.height + 70), (24, 26, 30))
    canvas.paste(base, (0, 70))
    draw = ImageDraw.Draw(canvas)

    draw.text((10, 8),
              "Transect diagnostic: bin summary + seam flags "
              f"(bin filter={bin_filter}, grade filter={grade_filter})",
              fill=(235, 235, 235))
    draw.text((10, 30),
              "top strip=depth bin colors; vertical lines=seams "
              "(green pass / amber watch / red fail); labels=quadrat pairs",
              fill=(190, 190, 190))

    valid_records = [q for q in validation["quadrats"] if q["valid"]]
    for record in valid_records:
        qid = record["quad_id"]
        bin_no = record["depth_bin"]
        if bin_filter is not None and bin_no != bin_filter:
            continue
        index = record["seq_index"]
        x0 = index * cfg.stride * 2
        x1 = x0 + cfg.quad_w * 2
        color = BIN_TINTS[bin_no % len(BIN_TINTS)]
        draw.rectangle([x0, 52, x1, 68], fill=color)
        draw.text((x0 + 4, 54), f"B{bin_no}", fill=(20, 20, 20))

        detail = parameters[qid]
        if index % 2 == 0:
            gains = detail["gain"]
            draw.text((x0 + 2, 72),
                      f"{qid} B{bin_no} g=({gains[0]:.2f},{gains[1]:.2f},{gains[2]:.2f})",
                      fill=color)

    for seam in seams:
        grade = "fail" if seam["color_grade"] == "fail" or seam["shift_grade"] == "fail" \
            else ("watch" if seam["over_threshold"] else "pass")
        if grade_filter is not None and grade != grade_filter:
            continue
        pair_bins = {seam["left_bin"], seam["right_bin"]}
        if bin_filter is not None and bin_filter not in pair_bins:
            continue
        x = seam["seam_global_x"] * 2
        color = GRADE_COLORS[grade]
        draw.line([(x, 70), (x, 70 + base.height)], fill=color, width=2)
        draw.rectangle([x - 44, 70, x + 44, 84], fill=(20, 20, 20))
        draw.text((x - 42, 72), seam["pair_id"], fill=color)

    # 侧栏：筛选后接缝的明细，可追溯到样方对与重叠区坐标
    side_x = base.width + 10
    draw.text((side_x, 10), "Seam details (filtered)", fill=(235, 235, 235))
    y = 34
    for seam in seams:
        grade = "fail" if seam["color_grade"] == "fail" or seam["shift_grade"] == "fail" \
            else ("watch" if seam["over_threshold"] else "pass")
        if grade_filter is not None and grade != grade_filter:
            continue
        pair_bins = {seam["left_bin"], seam["right_bin"]}
        if bin_filter is not None and bin_filter not in pair_bins:
            continue
        lines = [
            f"{seam['pair_id']} B{seam['left_bin']}->B{seam['right_bin']} [{grade}]",
            f"overlap x:{seam['overlap_global_x0']}-{seam['overlap_global_x1']}",
            f"dRGB=({seam['color_diff_r']:.1f},{seam['color_diff_g']:.1f},"
            f"{seam['color_diff_b']:.1f}) {seam['color_grade']}",
            f"shift={seam['shift_px_signed']:+.2f}px {seam['shift_grade']} "
            f"rho={seam['correlation']:.2f}",
            "",
        ]
        for line in lines:
            draw.text((side_x, y), line, fill=GRADE_COLORS[grade]
                      if grade != "pass" else (200, 200, 200))
            y += 14
            if y > base.height + 40:
                break
        if y > base.height + 40:
            break

    canvas.save(paths.diagnostic_png)


def load_seams(paths: ProjectPaths) -> list[dict]:
    return load_json(paths.seam_json)
