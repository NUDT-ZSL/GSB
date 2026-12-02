"""基音同步重叠相加 (TD-PSOLA) 时长伸缩。

特性:
- 先在整采样点上提取基音标记 (pitch marks), 浊音段标记间距即基音周期,
  帧长 (两周期) 与分析跳跃 (一周期) 随估计基音周期自适应
- 按分段 warp 计算标记目标位置, 量化到周期网格:
  拉长时同一源帧复制到多个网格, 压缩时争用同一网格自动跳过
- 合成事件间距恒等于源帧周期, 音高不随时长变化, Hann 窗 OLA 相位连续
- 清音 / 静音退化为固定周期标记
- 全程无随机分支, 同输入同配置重跑逐采样一致
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .pitch import estimate_period_frame


@dataclass
class Region:
    """warp 分段: 源 [src_start, src_end) 按 ratio 伸缩。"""

    src_start: int
    src_end: int
    ratio: float


@dataclass
class StretchResult:
    pcm: np.ndarray
    target_length: int
    actual_length: int
    regions: list[Region]
    # 每个合成事件的 (源位置, 输出位置, 周期, 是否浊音)
    event_map: list[tuple[float, float, float, bool]]

    def map_source_to_output(self, src_pos: float) -> float:
        """按事件锚点线性插值, 把源采样点重映射到输出位置。"""
        anchors = self.event_map
        if not anchors:
            return 0.0
        if src_pos <= anchors[0][0]:
            return anchors[0][1]
        if src_pos >= anchors[-1][0]:
            return anchors[-1][1]
        srcs = np.fromiter((a[0] for a in anchors), dtype=np.float64)
        idx = int(np.searchsorted(srcs, src_pos, side="right")) - 1
        idx = max(0, min(idx, len(anchors) - 2))
        s0, o0 = anchors[idx][0], anchors[idx][1]
        s1, o1 = anchors[idx + 1][0], anchors[idx + 1][1]
        if s1 == s0:
            return o0
        return o0 + (o1 - o0) * (src_pos - s0) / (s1 - s0)


def build_uniform_region(length: int, ratio: float, origin: int = 0) -> list[Region]:
    return [Region(origin, origin + length, ratio)]


def build_word_regions(word_bounds: list[tuple[int, int]],
                       word_ratios: list[float],
                       total_length: int,
                       gaps_hold_ratio: float = 1.0) -> list[Region]:
    """按词边界与词比例构造分段 warp, 词间停顿保持原时长。"""
    regions: list[Region] = []
    cursor = 0
    for (start, end), ratio in zip(word_bounds, word_ratios):
        if start > cursor:
            regions.append(Region(cursor, start, gaps_hold_ratio))
        regions.append(Region(start, end, float(ratio)))
        cursor = end
    if cursor < total_length:
        regions.append(Region(cursor, total_length, gaps_hold_ratio))
    return regions


def region_output_length(regions: list[Region]) -> int:
    return int(round(sum((r.src_end - r.src_start) * r.ratio for r in regions)))


def extract_pitch_marks(pcm: np.ndarray,
                        regions: list[Region],
                        unvoiced_period: float = 100.0,
                        estimate_frame: int = 800) -> list[tuple[int, float, bool]]:
    """提取整数采样点基音标记序列 [(mark, period, bool)]。"""
    marks: list[tuple[int, float, bool]] = []
    n = pcm.size
    for region in regions:
        pos = int(region.src_start)
        end = int(region.src_end)
        while pos < end:
            half = estimate_frame // 2
            lo, hi = max(0, pos - half), min(n, pos + half)
            period, _strength = estimate_period_frame(pcm[lo:hi])
            voiced = period > 0.0
            step = max(int(round(period if voiced else unvoiced_period)), 2)
            marks.append((pos, float(step), voiced))
            pos += step
    return marks


def _make_warper(regions: list[Region]):
    bounds = [(r.src_start, r.src_end, max(r.ratio, 1e-6)) for r in regions]

    def warp(src_sample: int) -> float:
        total = 0.0
        for lo, hi, ratio in bounds:
            if src_sample <= lo:
                break
            total += (min(src_sample, hi) - lo) * ratio
            if src_sample <= hi:
                break
        return total

    return warp


def _invert_warp(regions: list[Region], output_pos: float) -> float:
    """warp 的逆映射: 输出位置 -> 连续源位置。"""
    remaining = output_pos
    for region in regions:
        span_out = (region.src_end - region.src_start) * max(region.ratio, 1e-6)
        if remaining <= span_out:
            return region.src_start + remaining / max(region.ratio, 1e-6)
        remaining -= span_out
    return float(regions[-1].src_end)


def stretch(pcm: np.ndarray,
            regions: list[Region],
            sample_rate: int,
            unvoiced_period: float = 100.0) -> StretchResult:
    """执行分段基音同步重叠相加伸缩 (合成标记驱动 TD-PSOLA)。

    合成标记在输出轴按 ~1 个周期等距推进; 每个合成标记通过 warp 逆映射
    找到连续源位置, 再吸附到最近的整数基音标记帧。
    拉长时同一源帧被多个合成标记引用 (复制), 压缩时部分源标记无人引用 (跳过)。
    """
    n = int(pcm.size)
    target_length = region_output_length(regions)
    if n == 0 or not regions:
        return StretchResult(np.zeros(0, dtype=np.float64), target_length, 0, regions, [])

    marks = extract_pitch_marks(pcm, regions, unvoiced_period)
    mark_positions = np.asarray([m[0] for m in marks], dtype=np.int64)
    mark_periods = np.asarray([m[1] for m in marks], dtype=np.float64)
    mark_voiced = np.asarray([m[2] for m in marks], dtype=bool)

    out = np.zeros(target_length, dtype=np.float64)
    window_sum = np.zeros(target_length, dtype=np.float64)
    event_map: list[tuple[float, float, float, bool]] = []

    synth_pos = 0.0
    src_limit = float(regions[-1].src_end)
    while synth_pos < target_length:
        wanted_src = _invert_warp(regions, synth_pos)
        if wanted_src >= src_limit:
            break
        # 吸附到最近的整数基音标记
        nearest = int(np.argmin(np.abs(mark_positions - wanted_src)))
        src_center = int(mark_positions[nearest])
        period = float(mark_periods[nearest])
        voiced = bool(mark_voiced[nearest])

        frame_len = int(round(2.0 * period))
        half = frame_len // 2
        lo, hi = src_center - half, src_center + frame_len - half

        frame = np.zeros(frame_len, dtype=np.float64)
        c_lo, c_hi = max(lo, 0), min(hi, n)
        if c_hi > c_lo:
            frame[c_lo - lo:c_hi - lo] = pcm[c_lo:c_hi]
        window = np.hanning(frame_len + 1)[:-1] if frame_len > 1 else np.ones(1)
        windowed = frame * window

        period_int = max(int(round(period)), 2)
        out_center = int(round(synth_pos))
        if out_center >= target_length:
            continue
        o_lo, o_hi = out_center - half, out_center - half + frame_len
        w_lo, w_hi = max(o_lo, 0), min(o_hi, target_length)
        if w_hi > w_lo:
            out[w_lo:w_hi] += windowed[w_lo - o_lo:w_hi - o_lo]
            window_sum[w_lo:w_hi] += window[w_lo - o_lo:w_hi - o_lo]
        event_map.append((float(src_center), float(out_center), period, voiced))
        # 合成跳距 = 当前帧周期, 保证输出音高与源一致
        synth_pos += period

    nonzero = window_sum > 1e-9
    out[nonzero] /= window_sum[nonzero]
    return StretchResult(out, target_length, int(out.size), regions, event_map)
