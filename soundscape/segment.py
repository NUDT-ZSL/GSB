"""和弦段合并、最短时长约束与边界对齐。"""

from __future__ import annotations


def run_length_segments(labels):
    """把逐帧标签压缩为 [start_frame, end_frame, label] 段。"""
    segs = []
    for idx, label in enumerate(labels):
        if segs and segs[-1][2] == label:
            segs[-1][1] = idx + 1
        else:
            segs.append([idx, idx + 1, label])
    return segs


def enforce_min_duration(labels, min_frames):
    """短于最短时长的段并入较长的相邻段，直到满足约束。"""
    labels = list(labels)
    while True:
        segs = run_length_segments(labels)
        short = [s for s in segs if s[1] - s[0] < min_frames]
        if not short or len(segs) <= 1:
            break
        seg = short[0]
        idx = segs.index(seg)
        prev_len = segs[idx - 1][1] - segs[idx - 1][0] if idx > 0 else -1
        next_len = segs[idx + 1][1] - segs[idx + 1][0] if idx < len(segs) - 1 else -1
        if prev_len < 0 and next_len < 0:
            break
        if prev_len >= next_len:
            for i in range(seg[0], seg[1]):
                labels[i] = segs[idx - 1][2]
        else:
            for i in range(seg[0], seg[1]):
                labels[i] = segs[idx + 1][2]
    return labels


def align_boundaries(boundary_samples, event_edges, jitter_samples):
    """把段边界吸附到 jitter 范围内最近的音符事件起止点。"""
    aligned = []
    for b in boundary_samples:
        best = b
        best_dist = jitter_samples + 1
        for edge in event_edges:
            dist = abs(edge - b)
            if dist <= jitter_samples and dist < best_dist:
                best = edge
                best_dist = dist
        aligned.append(best)
    # 保证单调不重叠
    for i in range(1, len(aligned)):
        if aligned[i] < aligned[i - 1]:
            aligned[i] = aligned[i - 1]
    return aligned


def build_segments(labels, confidences, hop_size, sample_rate, region_offset,
                   region_end, event_edges, cfg):
    """输出覆盖整个待处理区间、互不重叠的和弦段。"""
    min_frames = max(1, round(cfg["min_duration_sec"] * sample_rate / hop_size))
    jitter_samples = int(cfg["boundary_jitter_sec"] * sample_rate)

    labels = enforce_min_duration(labels, min_frames)
    runs = run_length_segments(labels)

    raw_boundaries = [region_offset + r[0] * hop_size for r in runs[1:]]
    aligned = align_boundaries(raw_boundaries, sorted(event_edges), jitter_samples)

    segments = []
    starts = [region_offset] + aligned
    ends = aligned + [region_end]
    for run, start_s, end_s in zip(runs, starts, ends):
        f0, f1 = run[0], run[1]
        conf = sum(confidences[f0:f1]) / max(1, f1 - f0)
        segments.append({
            "start_sample": int(start_s),
            "end_sample": int(end_s),
            "start_sec": round(start_s / sample_rate, 6),
            "end_sec": round(end_s / sample_rate, 6),
            "duration_sec": round((end_s - start_s) / sample_rate, 6),
            "label": run[2],
            "confidence": round(conf, 6),
            "frame_range": [int(f0), int(f1)],
        })
    return segments
