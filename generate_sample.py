"""按固定种子生成管段检测样本。

生成内容（samples/segment_001/）：
  video_frames.csv   内窥视频逐帧元数据：帧号、亮度均值、运动区域像素计数
  accel_samples.csv  惯导三轴加速度采样序列
  meta.json          两路设备的采样率/帧率与各自时钟域的启动时刻
  ground_truth.json  人工标注的冲击事件真值与注入的线性时钟漂移参数

时钟模型（真值）：
  视频时钟：t_video = video_start_local + (t_true - video_start_true) * 1000
  惯导时钟：t_accel = accel_start_local
             + (t_true - accel_start_true) * 1000 * (1 + drift_ppm * 1e-6)
两路时钟互不同步，且惯导时钟随时间线性漂移。
"""
import csv
import json
import os

import numpy as np

SEED = 20261205
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "samples", "segment_001")

# 采集参数
FPS = 50                 # 视频帧率
ACCEL_FS = 200           # 加速度采样率 Hz
DURATION_S = 180.0       # 管段时长

# 时钟真值参数
VIDEO_START_TRUE_S = 100.0     # 视频设备启动的真值时刻
VIDEO_START_LOCAL_MS = 0       # 视频设备自身时钟在启动时的读数
ACCEL_START_TRUE_S = 97.3      # 惯导设备启动的真值时刻
ACCEL_START_LOCAL_MS = 5000    # 惯导设备自身时钟在启动时的读数
DRIFT_PPM = 500.0              # 惯导时钟相对视频时钟的漂移率

# 事件真值
N_EVENTS = 24
FIRST_EVENT_TRUE_S = 108.0
EVENT_SPACING_S = 6.5

# 注入的异常案例（用于验收配对剔除与漏检标注）
MISS_VIDEO_EVENT = 5         # 该事件视频漏采（惯导有、画面无）
MISS_ACCEL_EVENT = 11        # 该事件惯导信号弱于门限（画面有、振动无）
SPURIOUS_VIDEO_AFTER = 14    # 画面误检：该事件之后注入无对应振动的画面突变
SPURIOUS_VIDEO_OFFSET_S = 0.6
SPURIOUS_ACCEL_AFTER = 9     # 振动误检：该事件之后注入无对应画面的冲击
SPURIOUS_ACCEL_OFFSET_S = 1.1
MISALIGN_EVENT = 17          # 该事件画面特征被错位注入，形成误配观测
MISALIGN_SHIFT_MS = 800      # 错位量
WEAK_ACCEL_SCALE = 0.3       # MISS_ACCEL_EVENT 的幅值衰减系数（低于门限）


def true_event_times(rng):
    spacing = EVENT_SPACING_S + rng.uniform(-0.8, 0.8, size=N_EVENTS)
    return FIRST_EVENT_TRUE_S + np.cumsum(spacing) - spacing[0]


def video_time_ms(t_true_s):
    return VIDEO_START_LOCAL_MS + (t_true_s - VIDEO_START_TRUE_S) * 1000.0


def accel_time_ms(t_true_s):
    return (ACCEL_START_LOCAL_MS
            + (t_true_s - ACCEL_START_TRUE_S) * 1000.0
            * (1.0 + DRIFT_PPM * 1e-6))


def gen_video_frames(rng, events_true, spurious_true_s):
    n_frames = int(DURATION_S * FPS)
    brightness = 120.0 + rng.normal(0.0, 1.5, size=n_frames)
    motion = np.clip(rng.normal(500.0, 80.0, size=n_frames), 0.0, None)

    def inject(frame, b_drop, m_gain):
        for k, decay in enumerate((1.0, 0.5, 0.25)):
            f = frame + k
            if 0 <= f < n_frames:
                brightness[f] -= b_drop * decay
                motion[f] += m_gain * decay

    for idx, t in enumerate(events_true):
        if idx == MISS_VIDEO_EVENT:
            continue  # 视频漏采
        t_vid = video_time_ms(t)
        if idx == MISALIGN_EVENT:
            t_vid += MISALIGN_SHIFT_MS  # 画面特征错位，形成误配观测
        frame = int(round(t_vid * FPS / 1000.0))
        inject(frame, b_drop=32.0, m_gain=7500.0)

    # 画面误检：无对应振动事件的突发亮度变化
    spurious_frame = int(round(video_time_ms(spurious_true_s)
                               * FPS / 1000.0))
    inject(spurious_frame, b_drop=35.0, m_gain=8200.0)

    brightness = np.round(brightness, 4)
    motion = np.round(motion).astype(int)
    rows = [(f, float(brightness[f]), int(motion[f]))
            for f in range(n_frames)]
    return rows, spurious_frame


def gen_accel_samples(rng, events_true, spurious_true_s):
    n_samples = int(DURATION_S * ACCEL_FS)
    accel = rng.normal(0.0, 0.05, size=(n_samples, 3))
    accel[:, 2] += 9.8  # 重力分量

    def inject(sample, amp):
        length = int(0.05 * ACCEL_FS)  # 50 ms 衰减振荡
        t = np.arange(length) / ACCEL_FS
        pulse = amp * np.exp(-t / 0.012) * np.sin(2 * np.pi * 40 * t)
        s = slice(sample, min(sample + length, n_samples))
        accel[s, 2] += pulse[: s.stop - s.start]  # 主脉冲沿重力轴
        side = int(rng.integers(0, 2))  # 水平轴附带分量
        accel[s, side] += 0.3 * pulse[: s.stop - s.start]

    for idx, t in enumerate(events_true):
        t_acc = accel_time_ms(t)
        sample = int(round((t_acc - ACCEL_START_LOCAL_MS)
                           * ACCEL_FS / 1000.0))
        amp = 4.0 + rng.uniform(-0.5, 0.5)
        if idx == MISS_ACCEL_EVENT:
            amp *= WEAK_ACCEL_SCALE  # 低于门限，惯导漏检
        inject(sample, amp)

    # 振动误检：无对应画面事件的冲击
    spurious_sample = int(round(
        (accel_time_ms(spurious_true_s) - ACCEL_START_LOCAL_MS)
        * ACCEL_FS / 1000.0))
    inject(spurious_sample, 4.6)

    return np.round(accel, 6), spurious_sample


def main():
    rng = np.random.default_rng(SEED)
    events_true = true_event_times(rng)
    spurious_video_true = events_true[SPURIOUS_VIDEO_AFTER] \
        + SPURIOUS_VIDEO_OFFSET_S
    spurious_accel_true = events_true[SPURIOUS_ACCEL_AFTER] \
        + SPURIOUS_ACCEL_OFFSET_S

    os.makedirs(OUT_DIR, exist_ok=True)

    frames, spurious_frame = gen_video_frames(rng, events_true,
                                              spurious_video_true)
    with open(os.path.join(OUT_DIR, "video_frames.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame_idx", "brightness_mean", "motion_pixels"])
        w.writerows(frames)

    accel, spurious_sample = gen_accel_samples(rng, events_true,
                                               spurious_accel_true)
    with open(os.path.join(OUT_DIR, "accel_samples.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sample_idx", "ax", "ay", "az"])
        for i, row in enumerate(accel):
            w.writerow([i, row[0], row[1], row[2]])

    meta = {
        "segment_id": "segment_001",
        "video": {
            "fps": FPS,
            "start_time_ms": VIDEO_START_LOCAL_MS,
            "frame_count": len(frames),
        },
        "accel": {
            "sample_rate_hz": ACCEL_FS,
            "start_time_ms": ACCEL_START_LOCAL_MS,
            "sample_count": int(accel.shape[0]),
        },
    }
    with open(os.path.join(OUT_DIR, "meta.json"), "w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
        f.write("\n")

    ground_truth = {
        "impact_events_true_s": [round(float(t), 6) for t in events_true],
        "clock_model": {
            "video_start_true_s": VIDEO_START_TRUE_S,
            "video_start_local_ms": VIDEO_START_LOCAL_MS,
            "accel_start_true_s": ACCEL_START_TRUE_S,
            "accel_start_local_ms": ACCEL_START_LOCAL_MS,
            "drift_ppm": DRIFT_PPM,
        },
        "injected_cases": {
            "miss_video_event_index": MISS_VIDEO_EVENT,
            "miss_accel_event_index": MISS_ACCEL_EVENT,
            "spurious_video_frame": spurious_frame,
            "spurious_accel_sample": spurious_sample,
            "misalign_event_index": MISALIGN_EVENT,
            "misalign_shift_ms": MISALIGN_SHIFT_MS,
        },
    }
    with open(os.path.join(OUT_DIR, "ground_truth.json"), "w") as f:
        json.dump(ground_truth, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"样本已生成：{OUT_DIR}")
    print(f"  视频帧 {len(frames)}，加速度采样 {accel.shape[0]}，"
          f"冲击事件 {N_EVENTS}")


if __name__ == "__main__":
    main()
