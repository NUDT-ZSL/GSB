"""对生成帧重新定位关节位置，与投影基准逐帧比对。"""

from __future__ import annotations

import numpy as np

from .config import JOINTS

_SEARCH_RADIUS = 10  # 围绕基准位置的搜索窗半径（像素）
_MIN_RESPONSE = 30.0  # 低于该响应总强度视为关节不可见（被淹没）


def relocate_joints(
    frame: np.ndarray, baseline_screen: np.ndarray, in_frame: np.ndarray
) -> list:
    """在单帧内围绕投影基准重新定位各关节。

    返回逐关节字典列表：detected_screen_x/y、response、detected。
    高水体散射下关节标记与背景对比度趋零，此时 detected=False。
    """
    height, width = frame.shape[:2]
    background = np.median(frame.reshape(-1, 3), axis=0)
    contrast = np.linalg.norm(frame.astype(np.float64) - background, axis=-1)

    results = []
    for i, name in enumerate(JOINTS):
        entry = {
            "joint": name,
            "detected": False,
            "detected_screen_x": None,
            "detected_screen_y": None,
            "response": 0.0,
        }
        if not in_frame[i]:
            results.append(entry)
            continue
        cx, cy = baseline_screen[i]
        x0 = max(0, int(cx) - _SEARCH_RADIUS)
        x1 = min(width, int(cx) + _SEARCH_RADIUS + 1)
        y0 = max(0, int(cy) - _SEARCH_RADIUS)
        y1 = min(height, int(cy) + _SEARCH_RADIUS + 1)
        if x0 >= x1 or y0 >= y1:
            results.append(entry)
            continue
        window = contrast[y0:y1, x0:x1]
        peak_val = float(window.max())
        if peak_val < 8.0:
            results.append(entry)
            continue
        # 以基准投影为初值做高斯加权质心迭代：
        # 指尖间距近，全局峰值会跳到相邻关节，
        # 锚定局部盆地才能测出真实的形态偏差
        est_x, est_y = cx, cy
        total = 0.0
        for _ in range(3):
            r = 4
            sx0 = max(0, int(est_x) - r)
            sx1 = min(width, int(est_x) + r + 1)
            sy0 = max(0, int(est_y) - r)
            sy1 = min(height, int(est_y) + r + 1)
            if sx0 >= sx1 or sy0 >= sy1:
                break
            sub = contrast[sy0:sy1, sx0:sx1]
            yy, xx = np.mgrid[sy0:sy1, sx0:sx1].astype(np.float64)
            gauss = np.exp(-((xx - est_x) ** 2 + (yy - est_y) ** 2) / (2 * 2.0**2))
            weight = np.clip(sub - 8.0, 0.0, None) * gauss
            total = float(weight.sum())
            if total < 1e-9:
                break
            est_x = float((weight * xx).sum() / total)
            est_y = float((weight * yy).sum() / total)
        entry["response"] = total
        if total < _MIN_RESPONSE:
            results.append(entry)
            continue
        entry["detected"] = True
        entry["detected_screen_x"] = est_x
        entry["detected_screen_y"] = est_y
        results.append(entry)
    return results
