"""固定网格降采样与整数量化像素签名。"""

from __future__ import annotations

import numpy as np

from .config import SequenceConfig


def frame_signature(
    frame: np.ndarray,
    grid_rows: int,
    grid_cols: int,
    quant_step: int,
) -> np.ndarray:
    """把单帧画面降采样为固定长度的整数签名。

    流程：按固定网格切块 -> 每块取均值 -> 除以量化步长并四舍五入。
    返回一维 int64 数组；同一网格参数下签名长度恒定，与帧号无关。
    """
    if frame.ndim != 2:
        raise ValueError("签名仅接受二维灰度帧")
    height, width = frame.shape
    if height % grid_rows != 0 or width % grid_cols != 0:
        raise ValueError("画面尺寸必须能被网格行列整除，保证固定签名长度")
    block_h = height // grid_rows
    block_w = width // grid_cols
    blocks = frame.reshape(grid_rows, block_h, grid_cols, block_w)
    cell_mean = blocks.mean(axis=(1, 3), dtype=np.float64)
    signature = np.floor(cell_mean / quant_step + 0.5).astype(np.int64)
    return signature.reshape(-1)


def signatures_for_frames(
    frames: np.ndarray, cfg: SequenceConfig
) -> np.ndarray:
    """对整段帧序列逐帧生成签名，返回 shape (N, grid_rows*grid_cols)。"""
    signatures = np.empty(
        (frames.shape[0], cfg.grid_rows * cfg.grid_cols), dtype=np.int64
    )
    for index, frame in enumerate(frames):
        signatures[index] = frame_signature(
            frame, cfg.grid_rows, cfg.grid_cols, cfg.quant_step
        )
    return signatures
