"""独立逐边复指数参考基准。

严格按业务要求 7：直接对 float64 相位调用 np.cos / np.sin 得到
e^{i x} 的实部与虚部，不经过象限折叠、Cody-Waite、查表或多项式路径。
"""

from __future__ import annotations

import numpy as np


def reference_complex_exp(phases: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """返回 (ref_re=cos(x), ref_im=sin(x))，均为 float64 数组。"""
    x = np.asarray(phases, dtype=np.float64)
    ref_re = np.cos(x)
    ref_im = np.sin(x)
    return ref_re.astype(np.float64, copy=False), ref_im.astype(np.float64, copy=False)
