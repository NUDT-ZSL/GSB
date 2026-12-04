"""固定种子示例样本生成（业务要求 8）。

不读取任何外部数据：色片轮廓、光谱采样、玻璃厚度/折射率、邻接声明与
视点全部由固定 ``seed`` 的 NumPy 随机数生成，并刻意包含：

- 正常拼接色片（共享边、不同颜色玻璃）；
- 后层叠压色片与近共面冲突色片，用于深度裁决；
- 自交、重复编号、邻接矛盾、缺失邻接四类异常输入，用于错误标定。
"""

from __future__ import annotations

import numpy as np

from .models import GlassPieceInput, ProjectConfig, ViewSpec


def _spectrum(rng: np.random.Generator, hue_center: float) -> tuple[tuple[float, float], ...]:
    wavelengths = np.arange(400.0, 761.0, 20.0)
    band = np.exp(-0.5 * ((wavelengths - hue_center) / 55.0) ** 2)
    noise = rng.uniform(-0.04, 0.04, size=wavelengths.shape)
    transmittance = np.clip(0.12 + 0.78 * band + noise, 0.02, 0.98)
    return tuple((float(w), float(t)) for w, t in zip(wavelengths, transmittance))


def _piece(rng, piece_id, polygon, layer, neighbors, hue, thickness=None, n=None):
    return GlassPieceInput(
        piece_id=piece_id,
        polygon=tuple((float(x), float(y)) for x, y in polygon),
        spectrum=_spectrum(rng, hue),
        thickness_mm=float(thickness if thickness is not None else round(rng.uniform(2.2, 4.2), 3)),
        refractive_index=float(n if n is not None else round(rng.uniform(1.46, 1.55), 4)),
        install_layer=layer,
        neighbors=frozenset(neighbors),
    )


def generate_sample(seed: int = 20261205) -> dict:
    """生成示例输入包：色片列表（含异常）、全局配置与视点列表。"""
    rng = np.random.default_rng(seed)
    pieces: list[GlassPieceInput] = []

    # 四块规整色片拼成 4x4 窗口（共享边严格共线）。
    pieces.append(_piece(rng, "P0", [(0, 0), (2, 0), (2, 2), (0, 2)], 0, ["P1", "P2"], 610))
    pieces.append(_piece(rng, "P1", [(2, 0), (4, 0), (4, 2), (2, 2)], 0, ["P0", "P3"], 540))
    pieces.append(_piece(rng, "P2", [(0, 2), (2, 2), (2, 4), (0, 4)], 0, ["P0", "P3"], 470))
    pieces.append(_piece(rng, "P3", [(2, 2), (4, 2), (4, 4), (2, 4)], 0, ["P1", "P2"], 580))

    # 后层叠压色片：主体压在 P2/P3 上，右侧伸出前层覆盖区，
    # 正视/斜视时应表现为部分可见，伸出比例由固定种子样本确定。
    pieces.append(
        _piece(
            rng,
            "P4",
            [(0.6, 2.2), (4.6, 2.2), (4.6, 3.2), (0.6, 3.2)],
            2,
            [],
            500,
            thickness=3.6,
            n=1.52,
        )
    )

    # 近共面色片：与 P0 左上区域叠压，层间距极小，用于触发深度容差冲突。
    pieces.append(
        _piece(
            rng,
            "P5",
            [(0.2, 0.2), (1.4, 0.2), (1.4, 1.2), (0.2, 1.2)],
            5,
            [],
            660,
            thickness=2.8,
            n=1.50,
        )
    )

    # 近共面色片：与 P1 局部叠压，层间距 0.02，正视射线深度差落入容差，
    # 用于演示“深度差小于容差 -> 层号优先裁决”的遮挡冲突清单。
    pieces.append(
        _piece(
            rng,
            "P6",
            [(2.4, 0.3), (3.4, 0.3), (3.4, 1.1), (2.4, 1.1)],
            1,
            [],
            440,
            thickness=2.5,
            n=1.49,
        )
    )

    # ---- 四类异常输入（解析后应被跳过并写入错误条目） ----
    # 1) 自交蝴蝶结多边形。
    pieces.append(
        _piece(
            rng,
            "BAD_SELF",
            [(5, 0), (6, 1), (5, 1), (6, 0)],
            0,
            [],
            550,
        )
    )
    # 2) 重复编号。
    pieces.append(
        _piece(
            rng,
            "P0",
            [(7, 0), (8, 0), (8, 1), (7, 1)],
            0,
            [],
            550,
        )
    )
    # 3) 邻接声明互相矛盾（单向声明）。
    pieces.append(
        _piece(
            rng,
            "BAD_A",
            [(8, 2), (9, 2), (9, 3), (8, 3)],
            0,
            ["BAD_B"],
            550,
        )
    )
    pieces.append(
        _piece(
            rng,
            "BAD_B",
            [(9, 2), (10, 2), (10, 3), (9, 3)],
            0,
            [],
            550,
        )
    )
    # 4) 邻接声明指向不存在的色片。
    pieces.append(
        _piece(
            rng,
            "BAD_MISS",
            [(8, 4), (9, 4), (9, 5), (8, 5)],
            0,
            ["GHOST"],
            550,
        )
    )

    views = [
        ViewSpec(
            view_id="front",
            eye=(2.0, 2.0, 8.0),
            target=(2.0, 2.0, 0.0),
            up=(0.0, 1.0, 0.0),
            width_px=48,
            height_px=48,
            fov_y_deg=36.0,
            depth_tolerance=0.03,
        ),
        ViewSpec(
            view_id="oblique",
            eye=(6.5, 3.2, 5.0),
            target=(2.0, 2.0, 0.0),
            up=(0.0, 1.0, 0.0),
            width_px=48,
            height_px=48,
            fov_y_deg=40.0,
            depth_tolerance=0.03,
        ),
        ViewSpec(
            view_id="side",
            eye=(9.0, 2.0, 1.2),
            target=(2.0, 2.0, 0.0),
            up=(0.0, 1.0, 0.0),
            width_px=48,
            height_px=48,
            fov_y_deg=42.0,
            depth_tolerance=0.03,
        ),
    ]

    config = ProjectConfig(
        lead_width=0.16,
        cell_size=0.05,
        layer_spacing=0.02,
        seam_jump_threshold=0.35,
        neighborhood_dev_threshold=0.45,
        flux_loss_threshold=0.30,
        gap_background=0.0,
    )
    return {"pieces": pieces, "views": views, "config": config, "seed": seed}
