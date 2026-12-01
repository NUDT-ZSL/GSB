"""Load an optional external frame sequence for the size preflight.

Supported: ``.npy`` (N,H,W,3 or H,W,3 uint8), ``.npz`` with a frames-like
key, or a directory of ``.png`` frames. The shipped end-to-end run uses the
fixed-seed generator; this loader powers the required
``E_FRAME_SIZE_MISMATCH`` input validation path.
"""

from __future__ import annotations

import os

import numpy as np

from .errors import PipelineError
from .pngio import read_png


def load_frame_sequence(path: str) -> np.ndarray:
    if not os.path.exists(path):
        raise PipelineError("E_INPUT_NOT_FOUND", f"输入帧路径不存在: {path}")
    if os.path.isdir(path):
        files = sorted(
            f for f in os.listdir(path)
            if f.lower().endswith((".png", ".ppm", ".pgm")))
        if not files:
            raise PipelineError("E_INPUT_NOT_FOUND",
                                f"目录 {path} 中没有 PNG/PPM 帧")
        frames = [read_png(os.path.join(path, f)) for f in files]
        frames = [np.asarray(im, dtype=np.uint8) for im in frames]
        return np.stack(frames, axis=0)
    if path.endswith(".npy"):
        arr = np.load(path, allow_pickle=False)
    elif path.endswith(".npz"):
        z = np.load(path, allow_pickle=False)
        key = next((k for k in ("frames", "images", "data", "arr_0")
                   if k in z.files), z.files[0])
        arr = z[key]
    else:
        raise PipelineError("E_CONFIG_INVALID",
                            f"不支持的输入帧格式: {path}（支持 .npy/.npz/目录）")
    arr = np.asarray(arr, dtype=np.uint8)
    if arr.ndim == 3 and arr.shape[2] == 3:
        arr = arr[None, ...]
    if arr.ndim != 4 or arr.shape[3] != 3:
        raise PipelineError("E_FRAME_SIZE_MISMATCH",
                            f"输入帧数组形状非法: {arr.shape}，需要 N,H,W,3")
    return arr
