"""Equivalent ASCII diagnostic view for headless environments."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import SOURCE_KEYS

RAMP = " .:-=+*#%@"
SOURCE_GLYPH = {1: "C", 2: "K", 3: "B"}  # Cavity(recess), rocK, Branch
SOURCE_CN = {1: "凹腔 C", 2: "突岩 K", 3: "支洞 B"}


def _downsample_mean(image: np.ndarray, rows: int, cols: int) -> np.ndarray:
    h, w = image.shape
    bh = max(1, h // rows)
    bw = max(1, w // cols)
    h2 = bh * rows
    w2 = bw * cols
    crop = image[:h2, :w2]
    return crop.reshape(rows, bh, cols, bw).mean(axis=(1, 3))


def _downsample_any(mask: np.ndarray, rows: int, cols: int) -> np.ndarray:
    h, w = mask.shape
    bh = max(1, h // rows)
    bw = max(1, w // cols)
    h2 = bh * rows
    w2 = bw * cols
    crop = mask[:h2, :w2]
    return crop.reshape(rows, bh, cols, bw).any(axis=(1, 3))


def render_ascii(
    ao_denoised: np.ndarray,
    valid: np.ndarray,
    contact: np.ndarray,
    source_map: np.ndarray,
    meta: dict[str, Any] | None = None,
    width: int = 100,
) -> str:
    h, w = ao_denoised.shape
    cols = width
    rows = max(10, int(round(cols * h / w * 0.5)))  # character cells are ~2x tall
    ao_small = _downsample_mean(np.where(valid, ao_denoised, 0.0), rows, cols)
    src_small = _downsample_any(source_map > 0, rows, cols)
    contact_frac = _downsample_mean(contact.astype(np.float64), rows, cols)
    contact_small = contact_frac > 0.2

    lines: list[str] = []
    meta = meta or {}
    label = meta.get("session_label", meta.get("session", "session"))
    lines.append(f"=== 洞穴遮蔽诊断 ASCII 视图 | {label} | {w}x{h} -> {cols}x{rows} ===")
    lines.append("灰度/字符密度 = 去噪遮蔽因子 AO（空格=开阔 0，@=完全遮蔽 1）；"
                 "边界来源字母 C=凹腔轮廓 K=突岩投影 B=支洞入口；第二幅 X=接触阴影")
    lines.append("")

    for r in range(rows):
        line = []
        for c in range(cols):
            src_here = 0
            # Recover the dominant source code inside the block by checking the
            # source map downsample is binary; use glyph priority from a
            # per-block majority via the original block is unnecessary here:
            # the source mask overlay is computed below from block maxima.
            level = int(np.clip(ao_small[r, c], 0, 1) * (len(RAMP) - 1) + 0.5)
            ch = RAMP[level]
            line.append(ch)
        lines.append("".join(line).rstrip())

    lines.append("")
    lines.append("--- 遮挡边界来源带（C 凹腔 / K 突岩 / B 支洞）---")
    for r in range(rows):
        line = []
        for c in range(cols):
            if not src_small[r, c]:
                line.append(" ")
                continue
            # Pick the source glyph by sampling the corresponding block.
            bh = max(1, h // rows)
            bw = max(1, w // cols)
            block = source_map[r * bh:(r + 1) * bh, c * bw:(c + 1) * bw]
            codes, counts = np.unique(block[block > 0], return_counts=True)
            code = int(codes[np.argmax(counts)]) if len(codes) else 0
            line.append(SOURCE_GLYPH.get(code, "?"))
        lines.append("".join(line).rstrip())

    lines.append("")
    lines.append("--- 接触阴影掩码（X = 半径内近距离遮挡）---")
    for r in range(rows):
        line = ["X" if contact_small[r, c] else " " for c in range(cols)]
        lines.append("".join(line).rstrip())

    truth = meta.get("truth", [])
    if truth:
        lines.append("")
        lines.append("--- 指定像素解析真值对照（偏差 > 容差标记 !!）---")
        tol = meta.get("config", {}).get("truth_tol", 0.12)
        for row in truth:
            flag = "OK " if row.get("within_tolerance") else "!! "
            est = row.get("estimated_ao_raw")
            est_s = "None" if est is None else f"{est:.3f}"
            lines.append(
                f"  [{flag}] {row['id']:16s} pix={row['pixel']} "
                f"expect={row['expected_ao']:.3f} est_raw={est_s} "
                f"dev={row.get('deviation_raw', 999):.3f} tol={tol:.2f} "
                f"contact={row.get('contact_estimated')}/{row.get('contact_expected')}"
            )
        over = [r for r in truth if not r.get("within_tolerance")]
        lines.append(f"  真值偏差超限像素数: {len(over)} / {len(truth)}")

    den = meta.get("denoise", {})
    if den:
        lines.append("")
        lines.append(f"--- 滤波报告: 滤波前后最大差异={den.get('max_abs_diff')} ---")
        for item in den.get("top_diff_pixels", [])[:5]:
            lines.append(
                f"  diff#{item['rank']} pix={item['pixel']} raw={item['ao_raw']} "
                f"den={item['ao_denoised']} diff={item['abs_diff']} noise_sigma={item['sampling_noise_std']}"
            )
    bc = meta.get("boundary_consistency", {})
    if bc:
        lines.append("")
        lines.append("--- 边界与人工构造几何一致性 ---")
        for key, check in bc.items():
            if isinstance(check, dict):
                lines.append(
                    f"  {key:8s} matched={check.get('matched')} "
                    f"median_dist_px={check.get('anchor_median_dist_px')} "
                    f"len={check.get('component_length_px')} bbox={check.get('bbox_xyxy')}"
                )
    return "\n".join(lines)


def render_from_cache_bundle(bundle: dict[str, Any], width: int = 100) -> str:
    data = bundle["arrays"]
    meta = bundle["meta"]
    return render_ascii(
        ao_denoised=data["ao_denoised"],
        valid=data["valid"].astype(bool),
        contact=data["contact"].astype(bool),
        source_map=data["boundary_source"],
        meta=meta,
        width=width,
    )
