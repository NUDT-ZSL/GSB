"""按固定种子生成样方序列、深度记录、白平衡参数与重叠区标注。

造数模型（与业务校验一一对应，真值写入 generation_truth.json 供验收核对）：
    观测 = clip( 真实反射率 * 白平衡 * 档位衰减系数 + 档位背向散射基线 , 0, 1)
因此理想恢复为 (观测 - 基线) / 白平衡 / 衰减，分档最小二乘应还原 1/衰减 与基线。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .config import Config, ProjectPaths
from .utils import dump_json, quad_id, save_rgb_png

# 每档水层参数：衰减系数 a（乘在真实反射率上）与背向散射基线 b（暗像素趋近值）
BIN_WATER_MODEL = {
    0: {"a": (0.82, 0.90, 0.95), "b": (0.030, 0.035, 0.040)},
    1: {"a": (0.55, 0.72, 0.86), "b": (0.050, 0.060, 0.068)},
    2: {"a": (0.35, 0.58, 0.78), "b": (0.075, 0.088, 0.096)},
    3: {"a": (0.28, 0.50, 0.70), "b": (0.100, 0.115, 0.125)},
}

# 故意注入的异常：Q10 拍摄时样方相对测线向右平移 4px
EDGE_SHIFT_QUAD = "Q10"
EDGE_SHIFT_PX = 4.0
# 故意注入的未建模残色（白平衡表未覆盖该色偏），Q07 中性板无法完全收敛
RESIDUAL_TINT_QUAD = "Q07"
RESIDUAL_TINT = (1.045, 0.990, 0.965)
# 深度突变样方额外的未建模散射残差（暗卡未能完全表征的水体悬浮颗粒散射）
DEPTH_JUMP_QUAD = "Q07"
RESIDUAL_HAZE = (0.028, 0.012, 0.004)
# 深度记录缺失与档位声明冲突的脏数据样方
MISSING_DEPTH_QUAD = "Q11"
CONFLICT_QUAD = "Q05"

# 标定块统一布置在样方顶部非重叠带（x >= overlap），避免污染重叠区结构测量
NEUTRAL_BOX = (104, 6, 30, 16)           # x, y, w, h（样方局部坐标）
BACKGROUND_BOX = (58, 6, 34, 16)
DARK_BOX = (44, 28, 26, 16)              # 暗参照区（暗卡/稳定阴影），用于暗像素分位数


def _ellipse_mask(height: int, width: int, cy: float, cx: float,
                  ry: float, rx: float) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    value = ((yy - cy) / max(ry, 1e-6)) ** 2 + ((xx - cx) / max(rx, 1e-6)) ** 2
    return np.clip(1.5 - value, 0.0, 1.0)


def build_reef_canvas(cfg: Config) -> np.ndarray:
    """构造整条测线的底质真实反射率画布（H x W x 3，[0,1]）。"""
    rng = np.random.default_rng(cfg.seed)
    height, width = cfg.quad_h, cfg.canvas_w
    yy, xx = np.mgrid[0:height, 0:width]
    low_freq = (
        0.03 * np.sin(xx / 55.0)
        + 0.02 * np.cos(yy / 18.0)
        + 0.02 * np.sin((xx + yy) / 37.0)
    )
    sand_color = np.array([0.62, 0.58, 0.50])
    canvas = np.broadcast_to(sand_color, (height, width, 3)).copy()
    canvas += low_freq[..., None]
    canvas += rng.normal(0.0, 0.015, size=(height, width, 1))

    coral_palette = np.array([
        [0.78, 0.35, 0.30],
        [0.80, 0.55, 0.32],
        [0.55, 0.42, 0.62],
        [0.35, 0.60, 0.48],
        [0.70, 0.30, 0.45],
    ])
    for _ in range(64):
        cx = rng.uniform(0, width)
        cy = rng.uniform(10, height - 10)
        rx = rng.uniform(8, 26)
        ry = rng.uniform(6, 16)
        color = coral_palette[rng.integers(0, len(coral_palette))]
        color = color * rng.uniform(0.85, 1.1)
        mask = _ellipse_mask(height, width, cy, cx, ry, rx)
        rough = 1.0 + rng.normal(0.0, 0.08, size=(height, width))
        blob = np.clip(color[None, None, :] * rough[..., None], 0, 1)
        canvas = canvas * (1 - mask[..., None]) + blob * mask[..., None]

    for _ in range(16):
        cx = rng.uniform(0, width)
        cy = rng.uniform(6, height - 6)
        rx = rng.uniform(10, 30)
        ry = rng.uniform(2, 5)
        mask = _ellipse_mask(height, width, cy, cx, ry, rx) * 0.9
        dark = np.array([0.06, 0.07, 0.08])
        canvas = canvas * (1 - mask[..., None]) + dark * mask[..., None]
    return np.clip(canvas, 0.0, 1.0)


def _depth_list(cfg: Config) -> list[float]:
    return [2.8, 4.6, 6.3, 7.4, 9.8, 10.6, 11.9, 13.2, 14.4, 15.8, 16.7, 17.1]


def _bin_of_depth(depth: float, edges: tuple[float, ...]) -> int:
    return int(np.searchsorted(np.asarray(edges), depth, side="right"))


def _draw_local_card(quad: np.ndarray, box: tuple[int, int, int, int],
                     value: np.ndarray, jitter: float = 0.0) -> None:
    x, y, w, h = box
    region = quad[y:y + h, x:x + w]
    noise = np.random.default_rng(1234 + x + y).normal(0.0, jitter, region.shape)
    quad[y:y + h, x:x + w] = np.clip(value[None, None, :] + noise, 0, 1)


def generate_project(root: str | Path, cfg: Config | None = None) -> ProjectPaths:
    """生成整套本地样本文件，返回项目路径集合。"""
    cfg = cfg or Config()
    paths = ProjectPaths(Path(root))
    paths.ensure()
    rng = np.random.default_rng(cfg.seed + 7)
    reef = build_reef_canvas(cfg)
    depths = _depth_list(cfg)

    depth_rows: list[dict] = []
    wb_rows: list[dict] = []
    overlaps: list[dict] = []
    neutral_cards: dict[str, dict] = {}
    background_regions: dict[str, dict] = {}
    dark_regions: dict[str, dict] = {}
    truth: dict[str, object] = {
        "seed": cfg.seed,
        "bin_water_model": {
            str(b): {
                "attenuation": list(model["a"]),
                "backscatter": list(model["b"]),
                "ideal_gain": [1.0 / v for v in model["a"]],
            }
            for b, model in BIN_WATER_MODEL.items()
        },
        "edge_shift": {EDGE_SHIFT_QUAD: EDGE_SHIFT_PX},
        "residual_tint": {RESIDUAL_TINT_QUAD: list(RESIDUAL_TINT)},
        "quadrats": {},
    }

    for index in range(cfg.quad_count):
        qid = quad_id(index)
        x0 = index * cfg.stride
        shift = EDGE_SHIFT_PX if qid == EDGE_SHIFT_QUAD else 0.0
        crop = reef[:, x0 + int(round(shift)): x0 + cfg.quad_w + int(round(shift))].copy()

        # 中性色板（每样方固定局部位置，45% 中灰）与低饱和沙质背景块
        _draw_local_card(crop, NEUTRAL_BOX, np.array([0.45, 0.45, 0.45]), jitter=0.004)
        _draw_local_card(crop, BACKGROUND_BOX, np.array([0.40, 0.39, 0.37]), jitter=0.01)
        # 近零反射率暗参照区，观测值应趋近背向散射基线
        _draw_local_card(crop, DARK_BOX, np.array([0.012, 0.012, 0.012]), jitter=0.002)

        depth = depths[index]
        bin_no = _bin_of_depth(depth, cfg.depth_edges)
        model = BIN_WATER_MODEL[bin_no]
        a = np.asarray(model["a"], dtype=np.float64)
        b = np.asarray(model["b"], dtype=np.float64)
        wb = np.array([
            rng.uniform(0.92, 1.08),
            rng.uniform(0.94, 1.06),
            rng.uniform(0.90, 1.10),
        ])
        tint = np.array(RESIDUAL_TINT) if qid == RESIDUAL_TINT_QUAD else np.ones(3)
        haze = np.array(RESIDUAL_HAZE) if qid == DEPTH_JUMP_QUAD else np.zeros(3)
        observed = np.clip(crop * wb[None, None, :] * tint[None, None, :]
                           * a[None, None, :] + b[None, None, :]
                           + haze[None, None, :], 0.0, 1.0)
        save_rgb_png(paths.raw_png(qid), observed, bits=8)

        if qid != MISSING_DEPTH_QUAD:
            declared = 0 if qid == CONFLICT_QUAD else bin_no
            depth_rows.append({"quad_id": qid, "depth_m": f"{depth:.2f}",
                               "declared_bin": declared})
        wb_rows.append({
            "quad_id": qid,
            "wb_r": f"{wb[0]:.6f}", "wb_g": f"{wb[1]:.6f}", "wb_b": f"{wb[2]:.6f}",
        })
        neutral_cards[qid] = {"box_xywh": list(NEUTRAL_BOX), "target_reflectance": 0.45}
        background_regions[qid] = {"box_xywh": list(BACKGROUND_BOX)}
        dark_regions[qid] = {"box_xywh": list(DARK_BOX)}

        if index < cfg.quad_count - 1:
            declared = bin_no
            note = ""
            if qid == CONFLICT_QUAD:
                declared = 0  # 与深度推导档位(1)冲突
                note = "declared_bin conflict injected"
            overlaps.append({
                "pair": [qid, quad_id(index + 1)],
                "left_global_x0": x0 + cfg.stride,
                "right_global_x0": x0 + cfg.stride,
                "local_x0_left": cfg.stride,
                "local_x0_right": 0,
                "width": cfg.overlap,
                "y0": 0,
                "height": cfg.quad_h,
                "declared_bin_left": declared,
                "declared_bin_right": _bin_of_depth(depths[index + 1], cfg.depth_edges),
                "note": note,
            })

        truth["quadrats"][qid] = {
            "depth_m": depth,
            "bin": bin_no,
            "attenuation": a.tolist(),
            "backscatter": b.tolist(),
            "white_balance": wb.tolist(),
            "residual_tint": tint.tolist(),
            "residual_haze": haze.tolist(),
            "ideal_gain": (1.0 / (wb * tint * a)).tolist(),
            "shift_x_px": shift,
            "x0_canvas": x0,
        }

    from .utils import write_csv
    write_csv(paths.depths_csv, depth_rows, ["quad_id", "depth_m", "declared_bin"])
    write_csv(paths.white_balance_csv, wb_rows, ["quad_id", "wb_r", "wb_g", "wb_b"])
    dump_json(paths.overlap_json, {"overlaps": overlaps})
    dump_json(paths.neutral_json, neutral_cards)
    dump_json(paths.background_json, background_regions)
    dump_json(paths.input_dir / "dark_regions.json", dark_regions)
    dump_json(paths.bin_edges_json, {"depth_edges": list(cfg.depth_edges)})
    dump_json(paths.truth_json, truth)
    return paths
