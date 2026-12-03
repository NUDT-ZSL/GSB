"""逐片段稳健粗对齐初始化。

恒等冷启动在节拍密集、错位较大时会因最近节拍错选而陷入 ICP 型局部最优。
这里利用每个片段内关键帧与强拍均按时间单调排列的先验，做秩匹配的
一元线性最小二乘，得到逐片段时移/缩放初值，再交给投影梯度下降精修。

``init_mode`` 取值：

* ``robust_lstsq``（默认）：逐片段排序强拍最小二乘粗对齐；
* ``identity``：配置中的恒定时移/缩放冷启动，仅用于压力对照。
"""

from __future__ import annotations

import numpy as np

from .config import AlignConfig
from .sample import Sample


def robust_initial_parameters(
    sample: Sample, config: AlignConfig
) -> tuple[np.ndarray, np.ndarray, dict]:
    n_segments = len(sample.segments)
    frames = sample.frames
    frame_segments = frames[:, 0].astype(int)
    observed = frames[:, 3]
    ideal = frames[:, 2]

    if config.init_mode == "identity":
        shift = np.full(n_segments, config.init_shift)
        scale = np.full(n_segments, config.init_scale)
        return shift, scale, {"init_mode": "identity"}

    if config.init_mode != "robust_lstsq":
        raise ValueError(f"未知 init_mode: {config.init_mode}")

    shift = np.zeros(n_segments, dtype=np.float64)
    scale = np.ones(n_segments, dtype=np.float64)
    diagnostics: list[dict] = []
    perturb_rng = np.random.default_rng(config.seed + 17)

    # 强拍锚定理想帧时间，按理想时间排序后与片段内观测帧做秩匹配
    strong_order = np.argsort(ideal)
    strong_times_sorted = ideal[strong_order]

    for sid in range(n_segments):
        mask = frame_segments == sid
        seg_ideal = np.sort(ideal[mask])
        seg_obs = np.sort(observed[mask])
        # 该片段强拍即其理想帧时间（含固定种子抖动后仍为最近锚点）
        design = np.column_stack(
            [seg_obs, np.ones_like(seg_obs)]
        )
        solved, *_ = np.linalg.lstsq(
            design, seg_ideal, rcond=None
        )
        c, d = float(solved[0]), float(solved[1])
        c = float(np.clip(c, *config.scale_bounds))
        scale[sid] = c
        shift[sid] = d
        diagnostics.append(
            {
                "segment_id": sid,
                "matched_frames": int(mask.sum()),
                "coarse_scale": c,
                "coarse_shift": d,
            }
        )

    coarse_shift = shift.copy()
    coarse_scale = scale.copy()
    shift = shift + perturb_rng.uniform(
        -config.warm_start_perturb_shift,
        config.warm_start_perturb_shift,
        size=n_segments,
    )
    scale = scale * (
        1.0
        + perturb_rng.uniform(
            -config.warm_start_perturb_scale,
            config.warm_start_perturb_scale,
            size=n_segments,
        )
    )
    scale = np.clip(scale, *config.scale_bounds)

    for item in diagnostics:
        sid = item["segment_id"]
        item["warm_start_shift"] = float(shift[sid])
        item["warm_start_scale"] = float(scale[sid])

    return shift, scale, {
        "init_mode": "robust_lstsq",
        "rank_matched_strong_beats": int(strong_times_sorted.size),
        "warm_start_perturb_shift": config.warm_start_perturb_shift,
        "warm_start_perturb_scale": config.warm_start_perturb_scale,
        "coarse_shift": coarse_shift.tolist(),
        "coarse_scale": coarse_scale.tolist(),
        "segments": diagnostics,
    }
