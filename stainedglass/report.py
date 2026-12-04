"""核验报告与诊断视图中间数据落盘（业务要求 8）。

所有数组以固定 ``dtype`` 与固定排序写入 ``.npz``；文本报告使用固定
浮点格式与字典键排序，保证同一输入重复执行逐字节一致。像素热力图
额外输出纯标准库生成的 PGM/PPM，无需任何绘图依赖。
"""

from __future__ import annotations
import json
from pathlib import Path

import numpy as np

from .models import OWNER_LEAD


def save_view_npz(view_result, out_dir: str | Path) -> Path:
    """保存单视点诊断中间数据：亮度/颜色/归属/可见层/命中层/偏差热力。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{view_result.spec.view_id}_diagnostics.npz"
    hit_flat = np.empty(view_result.hit_owners.shape, dtype=object)
    for index, items in np.ndenumerate(view_result.hit_owners):
        hit_flat[index] = tuple(items)
    np.savez(
        path,
        brightness=np.asarray(view_result.brightness, dtype=np.float64),
        rgb=np.asarray(view_result.rgb, dtype=np.float64),
        owner=np.asarray(view_result.owner, dtype=np.int32),
        layer_mark=np.asarray(view_result.layer_mark, dtype=np.int32),
        hit_owners=hit_flat,
        deviation_heat=np.asarray(view_result.deviation_heat, dtype=np.float64),
        conflict_count=np.int32(len(view_result.conflicts)),
        rays_hit=np.int32(view_result.rays_hit),
        rays_lead=np.int32(view_result.rays_lead),
        rays_gap=np.int32(view_result.rays_gap),
        allow_pickle=True,
    )
    return path


def save_heatmap_pgm(view_result, out_dir: str | Path) -> Path:
    """偏差热力图写为 8 位 PGM（确定性，无外部依赖）。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{view_result.spec.view_id}_deviation.pgm"
    heat = np.asarray(view_result.deviation_heat, dtype=np.float64)
    peak = heat.max() if heat.size else 0.0
    normalized = heat / peak if peak > 1e-12 else heat
    pixels = np.clip(np.rint(normalized * 255.0), 0, 255).astype(np.uint8)
    header = f"P5\n{pixels.shape[1]} {pixels.shape[0]}\n255\n".encode("ascii")
    path.write_bytes(header + pixels.tobytes())
    return path


def save_owner_ppm(view_result, out_dir: str | Path) -> Path:
    """色片归属图写为 PPM，铅条黑色、缝隙白色、色片按编号确定性着色。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{view_result.spec.view_id}_owner.ppm"
    owner = np.asarray(view_result.owner, dtype=np.int32)
    valid_ids = [idx for idx in np.unique(owner) if idx >= 0]
    palette = _palette(len(valid_ids))
    image = np.full((owner.shape[0], owner.shape[1], 3), 255, dtype=np.uint8)
    image[owner == OWNER_LEAD] = (0, 0, 0)
    for k, idx in enumerate(valid_ids):
        image[owner == idx] = palette[k]
    header = f"P6\n{image.shape[1]} {image.shape[0]}\n255\n".encode("ascii")
    path.write_bytes(header + image.tobytes())
    return path


def _palette(count: int) -> list[tuple[int, int, int]]:
    rng = np.random.default_rng(20261205)
    colors = rng.integers(40, 220, size=(max(count, 1), 3), dtype=np.int64)
    return [tuple(int(v) for v in row) for row in colors]


def save_json(payload: dict, path: str | Path) -> Path:
    """确定性 JSON（键排序、固定缩进、不转义中文）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return target


def write_text_report(payload: dict, path: str | Path) -> Path:
    """生成人类可读的核验报告，数值使用固定小数位。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    lines.append("彩绘玻璃整窗透射预览核验报告")
    lines.append("=" * 34)
    lines.append(f"轮次: {payload['round_id']}  铅条宽度: {payload['lead_width']:.4f}")
    lines.append(
        f"有效色片: {payload['piece_count']}  解析错误: {payload['error_count']}  "
        f"共享缝: {payload['seam_count']}  叠压关系: {payload['overlap_count']}"
    )
    lines.append(
        f"整窗补偿前总亮度: {payload['distribution']['total_flux']:.6f} "
        f"均值: {payload['distribution']['mean_flux']:.6f} 标准差: {payload['distribution']['std_flux']:.6f}"
    )
    lines.append("")
    lines.append("[逐色片面积与亮度账目]")
    for row in payload["piece_rows"]:
        lines.append(
            f"  {row['piece_id']}: 毛面积={row['gross_area']:.4f} 栅格面积={row['raster_area']:.4f} "
            f"铅条={row['lead_area']:.4f} 叠压={row['overlapped_area']:.4f} "
            f"有效={row['effective_area']:.4f} 本征亮度={row['intrinsic_luminance']:.6f} "
            f"补偿前={row['flux_pre']:.6f} 补偿后={row['flux_post']:.6f}"
        )
    lines.append("")
    lines.append("[解析错误]")
    if payload["errors"]:
        for err in payload["errors"]:
            lines.append(f"  {err['piece_id']} [{err['code']}] {err['detail']}")
    else:
        lines.append("  无")
    lines.append("")
    lines.append("[视点可见性与冲突]")
    for view in payload["views"]:
        lines.append(
            f"  {view['view_id']}: 命中={view['rays_hit']} 铅条={view['rays_lead']} "
            f"缝隙={view['rays_gap']} 冲突={view['conflict_count']}"
        )
        for vis in view["visibility"]:
            if vis["state"] != "visible":
                lines.append(
                    f"    - {vis['piece_id']} {vis['state']} 可见占比={vis['visible_ratio']:.4f} "
                    f"前方={'>'.join(vis['front_chain']) or '-'}"
                )
    lines.append("")
    lines.append("[共享缝亮度跳变]")
    for jump in payload["seam_jumps"]:
        flag = "超限" if jump["exceeds"] else "正常"
        lines.append(
            f"  {jump['seam_id']} {jump['piece_a']}/{jump['piece_b']} "
            f"跳变={jump['jump']:.4f} [{flag}]"
        )
    lines.append("")
    lines.append("[待复核清单]")
    if payload["review_items"]:
        for item in payload["review_items"]:
            lines.append(
                f"  {item['piece_id']} 来源={item['source']} 偏差={item['deviation']:.4f} "
                f"视点={item['view_id']} {item['detail']}"
            )
    else:
        lines.append("  无")
    lines.append("")
    target.write_text("\n".join(lines), encoding="utf-8")
    return target
