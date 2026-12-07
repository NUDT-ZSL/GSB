"""固定种子合成工作台输入：近/远端单声道 WAV、内嵌真值 JSON、巢口影像巡检时刻表。

设计目标：所有真值（回声延迟分段、耦合强度、双讲起止、归属标签、逐帧状态）
都在生成时以同一套采样网格记录，供 evaluate 模块逐帧/逐区间核对。
运行时不访问网络，也不读取任何真实录音。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import (
    ATTRIB_BOX,
    ATTRIB_ECHO,
    ATTRIB_UNCERTAIN,
    AuditConfig,
    SCHEDULE_DIR,
    SAMPLES_DIR,
    STATE_DOUBLE,
    STATE_FAR_ONLY,
    STATE_NEAR_ONLY,
    STATE_QUIET,
)
from .io_utils import write_csv, write_json, write_wav


SCHEDULE_VERSION = "hive-inspection-schedule-v1"

# 养蜂人员提供的巢口影像巡检时刻表（时间基：各录音起点 T+0，单位秒）。
INSPECTION_ENTRIES: list[dict] = [
    {"inspection_id": "INS-01", "time_sec": 1.80, "location": "3号蜂箱·巢口A",
     "check_item": "夜间巢口影像例行巡检·第1轮", "note": "核对巢口封盖与出入情况"},
    {"inspection_id": "INS-02", "time_sec": 3.50, "location": "3号蜂箱·巢口A",
     "check_item": "夜间巢口影像例行巡检·第2轮", "note": "外部驱虫提示音播放时段"},
    {"inspection_id": "INS-03", "time_sec": 5.80, "location": "3号蜂箱·巢口B",
     "check_item": "夜间巢口影像例行巡检·第3轮", "note": "关注间断嗡鸣"},
    {"inspection_id": "INS-04", "time_sec": 8.30, "location": "3号蜂箱·巢口A",
     "check_item": "夜间巢口影像例行巡检·第4轮", "note": "提示音与蜂声可能重叠"},
    {"inspection_id": "INS-05", "time_sec": 9.90, "location": "3号蜂箱·巢口B",
     "check_item": "夜间巢口影像例行巡检·第5轮", "note": "重点复核双讲时段"},
    {"inspection_id": "INS-06", "time_sec": 12.40, "location": "3号蜂箱·巢口A",
     "check_item": "夜间巢口影像例行巡检·第6轮", "note": "提示音单独播放时段"},
    {"inspection_id": "INS-07", "time_sec": 15.00, "location": "3号蜂箱·巢口B",
     "check_item": "夜间巢口影像例行巡检·第7轮", "note": "蜂群活动观察"},
    {"inspection_id": "INS-08", "time_sec": 16.20, "location": "3号蜂箱·巢口B",
     "check_item": "夜间巢口影像例行巡检·第8轮", "note": "蜂群活动观察"},
    {"inspection_id": "INS-09", "time_sec": 18.30, "location": "3号蜂箱·巢口A",
     "check_item": "夜间巢口影像例行巡检·第9轮", "note": "收尾复核"},
]


@dataclass(frozen=True)
class Event:
    start_sec: float
    end_sec: float
    rms: float
    motif: int = 0
    f0: float = 185.0
    dips: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class DelaySegment:
    start_sec: float
    end_sec: float
    delay_samples: int
    coupling: float


@dataclass(frozen=True)
class TruthInterval:
    interval_id: str
    start_sec: float
    end_sec: float


@dataclass(frozen=True)
class TruthEpisode:
    episode_id: str
    start_sec: float
    end_sec: float
    label: str
    source: str
    note: str = ""


@dataclass(frozen=True)
class SampleSpec:
    sample_id: str
    title: str
    seed_offset: int
    description: str
    far_events: tuple[Event, ...]
    bee_events: tuple[Event, ...]
    delay_segments: tuple[DelaySegment, ...]
    double_intervals: tuple[TruthInterval, ...]
    attribution_episodes: tuple[TruthEpisode, ...]


def _sec_to_sample(sec: float, sr: int) -> int:
    return int(round(sec * sr))


def _hop_aligned(sec: float, cfg: AuditConfig) -> int:
    """把秒数吸附到帧移网格，保证真值边界与帧块严格对齐。"""
    return int(round(sec * cfg.sample_rate / cfg.hop)) * cfg.hop


def _smooth_envelope(n: int, sr: int, attack_sec: float = 0.008,
                     release_sec: float = 0.012) -> np.ndarray:
    env = np.ones(n, dtype=np.float64)
    a = max(1, int(attack_sec * sr))
    r = max(1, int(release_sec * sr))
    if n > 2 * max(a, r):
        env[:a] = np.linspace(0.0, 1.0, a)
        env[-r:] = np.linspace(1.0, 0.0, r)
    return env


def render_noise_buzz(n: int, sr: int, rms_target: float) -> np.ndarray:
    """宽带噪声嗡鸣式驱虫提示音：低通噪声 + 7Hz 脉冲包络。

    宽带特性使互相关峰在延迟维度唯一、无周期别名，用于延迟越界边界样本。
    固定内部种子，保证生成确定。
    """
    rng = np.random.default_rng(20261208 + 77)
    noise = rng.standard_normal(n)
    kernel = np.ones(12, dtype=np.float64) / 12.0
    smoothed = np.convolve(noise, kernel, mode="same")
    t = np.arange(n, dtype=np.float64) / sr
    pulse = (0.35 + 0.65 * (0.5 + 0.5 * np.sin(2.0 * np.pi * 7.0 * t + 0.4))) ** 1.3
    # 叠加少量高频电子成分，保留“提示音”质感但不破坏宽带相关性
    tone = 0.18 * np.sin(2.0 * np.pi * 1450.0 * t) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 2.3 * t))
    sig = 1.6 * smoothed * pulse + tone * pulse
    return _scale_rms(sig, rms_target)


def render_prompt(n: int, sr: int, rms_target: float, motif: int) -> np.ndarray:
    """合成外部扬声器播放的驱虫提示音：多音级电子提示 + 周期性幅度调制（略带嗡鸣质感）。"""
    if motif == 3:
        return render_noise_buzz(n, sr, rms_target)
    t = np.arange(n, dtype=np.float64) / sr
    patterns = (
        (740.0, 988.0, 1245.0, 988.0),
        (622.0, 830.0, 1046.0, 830.0, 622.0),
        (880.0, 1175.0, 1568.0),
    )
    freqs = patterns[motif % len(patterns)]
    note_len = n / len(freqs)
    sig = np.zeros(n, dtype=np.float64)
    for idx, freq in enumerate(freqs):
        a = int(round(idx * note_len))
        b = int(round((idx + 1) * note_len))
        if b <= a:
            continue
        tt = np.arange(b - a, dtype=np.float64) / sr
        phase = 2.0 * np.pi * freq * tt + 0.35 * idx
        note = (
            1.00 * np.sin(phase)
            + 0.28 * np.sin(2.0 * phase)
            + 0.12 * np.sin(3.0 * phase)
            + 0.05 * np.sin(4.0 * phase)
        )
        note *= _smooth_envelope(b - a, sr, 0.010, 0.018)
        sig[a:b] += note
    # 提示音的间断嗡鸣质感：10 Hz 幅度调制，深度 0.35（不置零，保持连续可相关）。
    am = 1.0 - 0.35 * (0.5 + 0.5 * np.sin(2.0 * np.pi * 10.0 * t + 0.7))
    sig *= am
    return _scale_rms(sig, rms_target)


def render_bee(n: int, sr: int, rms_target: float, f0: float = 185.0,
               dips: tuple[tuple[float, float], ...] = ()) -> np.ndarray:
    """合成蜂群异常嗡鸣：基频 + 谐波栈、轻微颤音与 6.5 Hz 起伏；支持指定短暂跌落。"""
    t = np.arange(n, dtype=np.float64) / sr
    vibrato = 1.0 + 0.008 * np.sin(2.0 * np.pi * 5.2 * t)
    phase = 2.0 * np.pi * f0 * np.cumsum(vibrato) / sr
    sig = np.zeros(n, dtype=np.float64)
    harmonic_amps = (1.0, 0.55, 0.34, 0.20, 0.11, 0.06)
    for k, amp in enumerate(harmonic_amps, start=1):
        sig += amp * np.sin(k * phase + 0.6 * k)
    sig /= sum(harmonic_amps)
    # 间断感：慢起伏包络，最低保留 0.44，避免完全静音。
    env = 0.72 + 0.28 * np.sin(2.0 * np.pi * 6.5 * t + 1.3)
    sig *= env
    for dip_start, dip_end in dips:
        a = int(round(dip_start * sr))
        b = int(round(dip_end * sr))
        a = max(0, min(n, a))
        b = max(0, min(n, b))
        if b > a:
            depth = np.ones(b - a)
            edge = max(2, int(0.006 * sr))
            depth[:edge] = np.linspace(1.0, 0.05, min(edge, len(depth)))
            depth[-edge:] = np.linspace(0.05, 1.0, min(edge, len(depth)))
            sig[a:b] *= depth
    return _scale_rms(sig, rms_target)


def render_ambient(n: int, sr: int, rng: np.random.Generator) -> np.ndarray:
    """箱内环境底噪：低电平白噪声 + 55 Hz 低频嗡声。"""
    white = rng.standard_normal(n) * 0.0060
    t = np.arange(n, dtype=np.float64) / sr
    rumble = 0.0040 * np.sin(2.0 * np.pi * 55.0 * t + rng.uniform(0, 6.28))
    return white + rumble


def _scale_rms(sig: np.ndarray, rms_target: float) -> np.ndarray:
    rms = float(np.sqrt(np.mean(sig * sig)) + 1e-12)
    scaled = sig * (rms_target / rms)
    peak = float(np.max(np.abs(scaled))) if scaled.size else 0.0
    if peak > 0.97:  # 保护 16-bit PCM，避免削波失真掩盖真值
        scaled *= 0.97 / peak
    return scaled


def build_sample_specs(cfg: AuditConfig) -> tuple[SampleSpec, ...]:
    """构造 1 个综合标准样本 + 3 个边界样本。时间均吸附到帧移网格。"""
    # 公共时间槽（秒，全部为 0.008s 帧移的整数倍）
    a0, a1 = 1.20, 3.80      # 远端提示音 #1（远单讲回声）
    b0, b1 = 4.60, 6.80      # 蜂声 #1（近单讲）
    c0, c1 = 7.60, 10.60     # 双讲 #1
    d0, d1 = 11.20, 13.40    # 远端提示音 #3（远单讲回声）
    e0, e1 = 14.20, 16.40    # 蜂声 #3（近单讲）
    f0, f1 = 17.00, 18.80    # 双讲 #2

    base_path = (DelaySegment(0.0, cfg.duration_sec, 96, 0.42),)

    s1 = SampleSpec(
        sample_id="s1_standard",
        title="综合标准样本：固定延迟/耦合 + 双讲 + 三类归属",
        seed_offset=101,
        description="已知回声延迟 96 采样(12ms)、耦合强度 0.42；含两段双讲与清晰近/远单讲片段。",
        far_events=(
            Event(a0, a1, rms=0.38, motif=0),
            Event(c0, c1, rms=0.36, motif=1),
            Event(d0, d1, rms=0.40, motif=2),
            Event(f0, f1, rms=0.36, motif=0),
        ),
        bee_events=(
            Event(b0, b1, rms=0.165, f0=182.0),
            Event(c0, c1, rms=0.130, f0=196.0),
            Event(e0, e1, rms=0.175, f0=176.0),
            Event(f0, f1, rms=0.120, f0=205.0),
        ),
        delay_segments=base_path,
        double_intervals=(
            TruthInterval("TRUTH-DI-01", c0, c1),
            TruthInterval("TRUTH-DI-02", f0, f1),
        ),
        attribution_episodes=(
            TruthEpisode("TRUTH-EP-01", a0, a1, ATTRIB_ECHO, "far_echo", "提示音经空气路径回传至蜂箱麦克风"),
            TruthEpisode("TRUTH-EP-02", b0, b1, ATTRIB_BOX, "near_bee", "清晰蜂群异常嗡鸣，远端静默"),
            TruthEpisode("TRUTH-EP-03", c0, c1, ATTRIB_UNCERTAIN, "both", "提示音与蜂声同时活动，单一归属证据不足"),
            TruthEpisode("TRUTH-EP-04", d0, d1, ATTRIB_ECHO, "far_echo", "提示音单独播放，回声延迟/耦合稳定"),
            TruthEpisode("TRUTH-EP-05", e0, e1, ATTRIB_BOX, "near_bee", "清晰蜂群异常嗡鸣，远端静默"),
            TruthEpisode("TRUTH-EP-06", f0, f1, ATTRIB_UNCERTAIN, "both", "提示音与蜂声同时活动"),
        ),
    )

    # 边界样本 1：回声延迟突变（96 -> 176 -> 224 越出允许搜索上限 -> 回到 96）
    s2 = SampleSpec(
        sample_id="s2_delay_jump",
        title="边界样本：回声延迟突变 + 越界延迟段",
        seed_offset=202,
        description="延迟在 9.0s 由 96 突变为 176（搜索范围内）；12.0-14.6s 提示音段延迟为 224，超出允许搜索上限 192；双讲区间跨越突变时刻。",
        far_events=(
            Event(1.04, 4.48, rms=0.40, motif=0),
            Event(7.60, 11.40, rms=0.37, motif=1),
            Event(12.00, 14.60, rms=0.42, motif=3),
        ),
        bee_events=(
            Event(5.00, 7.00, rms=0.170, f0=182.0),
            Event(8.00, 11.00, rms=0.130, f0=196.0),
            Event(15.00, 16.80, rms=0.180, f0=176.0),
            Event(17.20, 18.60, rms=0.165, f0=205.0),
        ),
        delay_segments=(
            DelaySegment(0.00, 9.00, 96, 0.40),
            DelaySegment(9.00, 12.00, 176, 0.40),
            DelaySegment(12.00, 14.60, 224, 0.38),
            DelaySegment(14.60, cfg.duration_sec, 96, 0.40),
        ),
        double_intervals=(
            TruthInterval("TRUTH-DI-01", 8.00, 11.00),
        ),
        attribution_episodes=(
            TruthEpisode("TRUTH-EP-01", 1.04, 4.48, ATTRIB_ECHO, "far_echo", "稳定 96 采样延迟回声"),
            TruthEpisode("TRUTH-EP-02", 5.00, 7.00, ATTRIB_BOX, "near_bee", "近单讲蜂声"),
            TruthEpisode("TRUTH-EP-03", 8.00, 11.00, ATTRIB_UNCERTAIN, "both", "双讲跨越 9.0s 延迟突变，冻结期间路径变化"),
            TruthEpisode("TRUTH-EP-04", 12.00, 14.60, ATTRIB_ECHO, "far_echo",
                         "真实延迟 224 越出搜索范围，对齐失配使残差与远端高度相关"),
            TruthEpisode("TRUTH-EP-05", 15.00, 16.80, ATTRIB_BOX, "near_bee", "近单讲蜂声"),
            TruthEpisode("TRUTH-EP-06", 17.20, 18.60, ATTRIB_BOX, "near_bee", "近单讲蜂声"),
        ),
    )

    # 边界样本 2：远端强、近端弱（强提示音 + 微弱蜂声，能量比处于模糊带）
    s3 = SampleSpec(
        sample_id="s3_far_strong_near_weak",
        title="边界样本：远端强 / 近端弱",
        seed_offset=303,
        description="远端提示音 RMS 0.55、耦合 0.50，回声能量很强；蜂声 RMS 仅 0.045-0.06，"
                    "弱本地成分必须依靠残差与多线索+滞后检出，不能只看单一能量门限。",
        far_events=(
            Event(a0, a1, rms=0.55, motif=0),
            Event(c0, c1, rms=0.55, motif=1),
            Event(d0, d1, rms=0.52, motif=2),
            Event(f0, f1, rms=0.55, motif=0),
        ),
        bee_events=(
            Event(b0, b1, rms=0.060, f0=182.0),
            Event(c0, c1, rms=0.045, f0=196.0),
            Event(e0, e1, rms=0.058, f0=176.0),
            Event(f0, f1, rms=0.042, f0=205.0, dips=((17.70, 17.78),)),
        ),
        delay_segments=(DelaySegment(0.0, cfg.duration_sec, 96, 0.50),),
        double_intervals=(
            TruthInterval("TRUTH-DI-01", c0, c1),
            TruthInterval("TRUTH-DI-02", f0, f1),
        ),
        attribution_episodes=(
            TruthEpisode("TRUTH-EP-01", a0, a1, ATTRIB_ECHO, "far_echo", "强远端回声"),
            TruthEpisode("TRUTH-EP-02", b0, b1, ATTRIB_BOX, "near_bee", "弱但可检的近单讲蜂声"),
            TruthEpisode("TRUTH-EP-03", c0, c1, ATTRIB_UNCERTAIN, "both", "强回声下的弱蜂声双讲，证据模糊"),
            TruthEpisode("TRUTH-EP-04", d0, d1, ATTRIB_ECHO, "far_echo", "强远端回声"),
            TruthEpisode("TRUTH-EP-05", e0, e1, ATTRIB_BOX, "near_bee", "弱但可检的近单讲蜂声"),
            TruthEpisode("TRUTH-EP-06", f0, f1, ATTRIB_UNCERTAIN, "both", "强回声下的极弱蜂声双讲"),
        ),
    )

    # 边界样本 3：两端同时强活动（长双讲、内部 80ms 抖动跌落、短近讲片段）
    s4 = SampleSpec(
        sample_id="s4_both_active",
        title="边界样本：两端同时活动 + 区间抖动合并 + 长冻结",
        seed_offset=404,
        description="蜂声与提示音均强；双讲 #1 内部 8.88-8.96s 有 80ms 蜂声跌落（不得拆成两段）；"
                    "双讲 #2 持续 1.8s 考验系数冻结与恢复。",
        far_events=(
            Event(a0, a1, rms=0.40, motif=0),
            Event(c0, c1, rms=0.44, motif=1),
            Event(d0, d1, rms=0.40, motif=2),
            Event(f0, f1, rms=0.44, motif=0),
        ),
        bee_events=(
            Event(b0, b1, rms=0.220, f0=182.0),
            Event(c0, c1, rms=0.210, f0=196.0, dips=((8.88, 8.96),)),
            Event(10.88, 11.12, rms=0.180, f0=210.0),
            Event(e0, e1, rms=0.205, f0=176.0),
            Event(f0, f1, rms=0.200, f0=205.0),
        ),
        delay_segments=(DelaySegment(0.0, cfg.duration_sec, 96, 0.42),),
        double_intervals=(
            TruthInterval("TRUTH-DI-01", c0, c1),
            TruthInterval("TRUTH-DI-02", f0, f1),
        ),
        attribution_episodes=(
            TruthEpisode("TRUTH-EP-01", a0, a1, ATTRIB_ECHO, "far_echo", "稳定回声"),
            TruthEpisode("TRUTH-EP-02", b0, b1, ATTRIB_BOX, "near_bee", "强近单讲蜂声"),
            TruthEpisode("TRUTH-EP-03", c0, c1, ATTRIB_UNCERTAIN, "both", "强双讲，内部含 80ms 抖动跌落"),
            TruthEpisode("TRUTH-EP-04", (10.88), 11.12, ATTRIB_BOX, "near_bee", "双讲间隙中的短促近讲蜂声"),
            TruthEpisode("TRUTH-EP-05", d0, d1, ATTRIB_ECHO, "far_echo", "稳定回声"),
            TruthEpisode("TRUTH-EP-06", e0, e1, ATTRIB_BOX, "near_bee", "强近单讲蜂声"),
            TruthEpisode("TRUTH-EP-07", f0, f1, ATTRIB_UNCERTAIN, "both", "长双讲，触发长冻结"),
        ),
    )
    return (s1, s2, s3, s4)


def _event_active_at(events: tuple[Event, ...], t_sample: int, sr: int) -> bool:
    t_sec = t_sample / sr
    return any(ev.start_sec <= t_sec < ev.end_sec for ev in events)


def _delay_at(delay_segments: tuple[DelaySegment, ...], t_sample: int, sr: int):
    t_sec = t_sample / sr
    for seg in delay_segments:
        if seg.start_sec <= t_sec < seg.end_sec:
            return seg
    return delay_segments[-1]


def render_sample(spec: SampleSpec, cfg: AuditConfig) -> dict:
    sr = cfg.sample_rate
    n = int(cfg.duration_sec * sr)
    rng = np.random.default_rng(cfg.seed + spec.seed_offset)

    far = np.zeros(n, dtype=np.float64)
    for idx, ev in enumerate(spec.far_events):
        a = _hop_aligned(ev.start_sec, cfg)
        b = _hop_aligned(ev.end_sec, cfg)
        far[a:b] += render_prompt(b - a, sr, ev.rms, ev.motif)

    bee = np.zeros(n, dtype=np.float64)
    for ev in spec.bee_events:
        a = _hop_aligned(ev.start_sec, cfg)
        b = _hop_aligned(ev.end_sec, cfg)
        # 跌落区间按绝对采样换算为事件内偏移
        dips_rel = tuple(
            (max(0, _sec_to_sample(ds, sr) - a), max(0, _sec_to_sample(de, sr) - a))
            for ds, de in ev.dips
        )
        buzz = render_bee(b - a, sr, ev.rms, f0=ev.f0)
        for da, db in dips_rel:
            da = max(0, min(b - a, da))
            db = max(0, min(b - a, db))
            if db > da:
                edge = max(2, int(0.006 * sr))
                depth = np.ones(db - da)
                depth[:edge] = np.linspace(1.0, 0.05, min(edge, len(depth)))
                depth[-edge:] = np.linspace(0.05, 1.0, min(edge, len(depth)))
                buzz[da:db] *= depth
        bee[a:b] += buzz

    echo = np.zeros(n, dtype=np.float64)
    for seg in spec.delay_segments:
        a = _hop_aligned(seg.start_sec, cfg)
        b = _hop_aligned(seg.end_sec, cfg)
        padded = np.concatenate([np.zeros(seg.delay_samples, dtype=np.float64), far])
        echo[a:b] = seg.coupling * padded[a:b]

    ambient = render_ambient(n, sr, rng)
    near = bee + echo + ambient

    # ---- 内嵌逐帧真值（与分析管线同一帧网格）----
    n_frames = cfg.n_frames
    frame_truth: list[str] = []
    frame_delay: list[int | None] = []
    for f in range(n_frames):
        block_start = f * cfg.hop
        far_on = _event_active_at(spec.far_events, block_start, sr)
        bee_on = _event_active_at(spec.bee_events, block_start, sr)
        if far_on and bee_on:
            frame_truth.append(STATE_DOUBLE)
        elif far_on:
            frame_truth.append(STATE_FAR_ONLY)
        elif bee_on:
            frame_truth.append(STATE_NEAR_ONLY)
        else:
            frame_truth.append(STATE_QUIET)
        dseg = _delay_at(spec.delay_segments, block_start, sr)
        frame_delay.append(int(dseg.delay_samples))

    truth = {
        "schema": "beehive-audit-truth/v1",
        "sample_id": spec.sample_id,
        "title": spec.title,
        "description": spec.description,
        "seed": cfg.seed,
        "seed_offset": spec.seed_offset,
        "sample_rate": sr,
        "duration_sec": cfg.duration_sec,
        "n_samples": n,
        "frame_grid": {"frame_len": cfg.frame_len, "hop": cfg.hop,
                       "window": cfg.window, "n_frames": n_frames,
                       "frame_representation": "frame f 代表块 [f*hop, (f+1)*hop)"},
        "schedule_version": SCHEDULE_VERSION,
        "echo_path": [
            {"segment_id": f"EPATH-{i + 1:02d}",
             "start_sample": _hop_aligned(seg.start_sec, cfg),
             "end_sample": _hop_aligned(seg.end_sec, cfg),
             "start_sec": seg.start_sec, "end_sec": seg.end_sec,
             "delay_samples": seg.delay_samples,
             "delay_ms": round(seg.delay_samples / sr * 1000.0, 3),
             "coupling": seg.coupling}
            for i, seg in enumerate(spec.delay_segments)
        ],
        "far_events": [
            {"start_sample": _hop_aligned(ev.start_sec, cfg),
             "end_sample": _hop_aligned(ev.end_sec, cfg),
             "start_sec": ev.start_sec, "end_sec": ev.end_sec,
             "rms_target": ev.rms, "motif": ev.motif}
            for ev in spec.far_events
        ],
        "bee_events": [
            {"start_sample": _hop_aligned(ev.start_sec, cfg),
             "end_sample": _hop_aligned(ev.end_sec, cfg),
             "start_sec": ev.start_sec, "end_sec": ev.end_sec,
             "rms_target": ev.rms, "f0_hz": ev.f0,
             "dips_sec": [list(d) for d in ev.dips]}
            for ev in spec.bee_events
        ],
        "double_intervals": [
            {"interval_id": ti.interval_id,
             "start_sample": _hop_aligned(ti.start_sec, cfg),
             "end_sample": _hop_aligned(ti.end_sec, cfg),
             "start_sec": ti.start_sec, "end_sec": ti.end_sec,
             "duration_samples": _hop_aligned(ti.end_sec, cfg) - _hop_aligned(ti.start_sec, cfg)}
            for ti in spec.double_intervals
        ],
        "attribution_episodes": [
            {"episode_id": ep.episode_id,
             "start_sample": _hop_aligned(ep.start_sec, cfg),
             "end_sample": _hop_aligned(ep.end_sec, cfg),
             "start_sec": ep.start_sec, "end_sec": ep.end_sec,
             "label": ep.label, "source": ep.source, "note": ep.note}
            for ep in spec.attribution_episodes
        ],
        "frame_truth": frame_truth,
        "frame_truth_delay": frame_delay,
    }
    return {"near": near, "far": far, "truth": truth}


def write_schedule(input_dir: Path, cfg: AuditConfig) -> Path:
    sched_dir = input_dir / "schedule"
    sched_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for entry in INSPECTION_ENTRIES:
        total_ms = int(round(entry["time_sec"] * 1000))
        hh, rem = divmod(total_ms, 3_600_000)
        mm, rem = divmod(rem, 60_000)
        ss, ms = divmod(rem, 1000)
        rows.append({
            "inspection_id": entry["inspection_id"],
            "time_sec": f"{entry['time_sec']:.2f}",
            "clock_label": f"T+{hh:02d}:{mm:02d}:{ss:02d}.{ms:03d}",
            "location": entry["location"],
            "check_item": entry["check_item"],
            "note": entry["note"],
        })
    csv_path = sched_dir / "inspection_schedule.csv"
    write_csv(csv_path, rows,
              ["inspection_id", "time_sec", "clock_label", "location", "check_item", "note"])
    write_json(sched_dir / "inspection_schedule.json",
               {"schema": SCHEDULE_VERSION, "time_base": "seconds_from_recording_start",
                "sample_rate": cfg.sample_rate, "entries": INSPECTION_ENTRIES})
    return csv_path


def build_inputs(input_dir: Path | str | None = None, cfg: AuditConfig | None = None) -> dict:
    """生成全部输入：时刻表 + 4 个样本目录（near.wav/far.wav/truth.json）。"""
    cfg = cfg or AuditConfig()
    input_dir = Path(input_dir) if input_dir else Path(SAMPLES_DIR).parent
    input_dir.mkdir(parents=True, exist_ok=True)
    schedule_csv = write_schedule(input_dir, cfg)

    samples_root = input_dir / "samples"
    if samples_root.exists():
        import shutil
        shutil.rmtree(samples_root)
    samples_root.mkdir(parents=True, exist_ok=True)

    specs = build_sample_specs(cfg)
    written = []
    for spec in specs:
        bundle = render_sample(spec, cfg)
        sdir = samples_root / spec.sample_id
        sdir.mkdir(parents=True, exist_ok=True)
        write_wav(sdir / "near.wav", cfg.sample_rate, bundle["near"])
        write_wav(sdir / "far.wav", cfg.sample_rate, bundle["far"])
        write_json(sdir / "truth.json", bundle["truth"])
        written.append({"sample_id": spec.sample_id,
                        "near_wav": str((sdir / "near.wav").relative_to(input_dir.parent)),
                        "far_wav": str((sdir / "far.wav").relative_to(input_dir.parent)),
                        "truth": str((sdir / "truth.json").relative_to(input_dir.parent)),
                        "n_samples": bundle["truth"]["n_samples"],
                        "n_frames": bundle["truth"]["frame_grid"]["n_frames"]})
    manifest = {"schema": "beehive-inputs-manifest/v1", "seed": cfg.seed,
                "config": cfg.to_dict(), "schedule_csv": str(schedule_csv),
                "samples": written}
    write_json(input_dir / "input_manifest.json", manifest)
    return manifest
