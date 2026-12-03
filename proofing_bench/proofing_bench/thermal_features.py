"""红外温度特征通道与两路时间戳对齐。"""

import numpy as np


def _segment_stats(segment):
    flattened = segment.reshape(len(segment), -1)
    values = flattened.ravel()
    q10, q50, q90 = np.quantile(values, [0.10, 0.50, 0.90])
    return np.array([q10, q50, q90, values.mean()], dtype=np.float64)


def extract_thermal_channel(thermal_frames, timestamps):
    """批次级温度通道：整段/首段/末段分位与均值 + 升温斜率。

    视图缺损时返回 ``channel_missing=True`` 缺失标记，不做补零。
    同时返回热梯度强度原始分量（逐帧空间梯度幅值均值），
    供可靠度估计使用。
    """
    if thermal_frames is None or len(thermal_frames) == 0:
        return {
            "channel_missing": True,
            "vector": None,
            "raw_gradient": None,
            "summary": None,
        }

    frames = np.asarray(thermal_frames, dtype=np.float64)
    n_frames = len(frames)
    split = max(1, n_frames // 2)

    overall = _segment_stats(frames)
    early = _segment_stats(frames[:split])
    late = _segment_stats(frames[split:])

    minute_means = frames.reshape(n_frames, -1).mean(axis=1)
    x_values = np.asarray(timestamps, dtype=np.float64)
    if n_frames >= 2 and np.ptp(x_values) > 0:
        slope = float(np.polyfit(x_values, minute_means, 1)[0])
    else:
        slope = 0.0

    # 先做两轮 3x3 均匀空间平滑（等效 5x5 量级低通），
    # 抑制低可靠传感器噪声被误计为结构热梯度
    smoothed = frames
    for _ in range(2):
        padded = np.pad(smoothed, ((0, 0), (1, 1), (1, 1)), mode="edge")
        averaged = np.zeros_like(smoothed)
        for offset_y in range(3):
            for offset_x in range(3):
                averaged += padded[
                    :,
                    offset_y: offset_y + smoothed.shape[1],
                    offset_x: offset_x + smoothed.shape[2],
                ]
        smoothed = averaged / 9.0
    vertical_grad = np.diff(smoothed, axis=1)
    horizontal_grad = np.diff(smoothed, axis=2)
    raw_gradient = float(
        np.mean(np.abs(vertical_grad)) + np.mean(np.abs(horizontal_grad))
    )

    vector = np.concatenate([overall, early, late, [slope]])
    summary = {
        "n_frames": int(n_frames),
        "overall_q10": float(overall[0]),
        "overall_q50": float(overall[1]),
        "overall_q90": float(overall[2]),
        "overall_mean": float(overall[3]),
        "early_mean": float(early[3]),
        "late_mean": float(late[3]),
        "warming_slope": slope,
        "thermal_gradient": raw_gradient,
        "minute_means": minute_means,
    }
    return {
        "channel_missing": False,
        "vector": vector.astype(np.float64),
        "raw_gradient": raw_gradient,
        "summary": summary,
    }


def align_timestamps(ts_texture, ts_thermal, tolerance):
    """按批次与时间戳对齐两路视图。

    两路均存在时逐一配对（逐分钟同位置采集），最大错位超过容差则
    判定为不可对齐批次。任一路缺损由调用方按缺失标记处理。
    """
    if ts_texture is None or ts_thermal is None:
        return {"aligned": False, "reason": "missing_channel",
                "max_offset": None, "pairs": 0}
    if len(ts_texture) != len(ts_thermal):
        return {"aligned": False, "reason": "length_mismatch",
                "max_offset": None, "pairs": 0}

    offsets = np.abs(
        np.asarray(ts_texture, dtype=np.float64)
        - np.asarray(ts_thermal, dtype=np.float64)
    )
    max_offset = float(offsets.max())
    if max_offset > tolerance:
        return {
            "aligned": False,
            "reason": "timestamp_offset_exceeds_tolerance",
            "max_offset": max_offset,
            "pairs": len(offsets),
        }
    return {
        "aligned": True,
        "reason": "ok",
        "max_offset": max_offset,
        "pairs": len(offsets),
    }
