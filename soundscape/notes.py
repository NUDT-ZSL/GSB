"""跨帧音高聚类：把逐帧候选音高聚合为活动音符事件。"""

from __future__ import annotations

from .salience import midi_to_name


def cluster_note_events(frame_candidates, frame_metas, hop_size, cfg):
    """把逐帧候选音高按 MIDI 音高跨帧聚类为音符事件。

    低显著性弱声部标记 weak=True，保留不丢弃。
    """
    max_gap = int(cfg["max_gap_frames"])
    min_frames = int(cfg["min_event_frames"])
    weak_ratio = float(cfg["weak_salience_ratio"])
    min_match = float(cfg.get("min_event_match", 0.0))
    min_salience = float(cfg.get("min_event_salience", 0.0))

    by_midi = {}
    for f_idx, candidates in enumerate(frame_candidates):
        for cand in candidates:
            by_midi.setdefault(cand["midi"], []).append((f_idx, cand))

    events = []
    for midi, occurrences in sorted(by_midi.items()):
        occurrences.sort(key=lambda item: item[0])
        groups = []
        current = [occurrences[0]]
        for occ in occurrences[1:]:
            if occ[0] - current[-1][0] <= max_gap + 1:
                current.append(occ)
            else:
                groups.append(current)
                current = [occ]
        groups.append(current)
        for group in groups:
            if len(group) < min_frames:
                continue
            first_frame = group[0][0]
            last_frame = group[-1][0]
            start_sample = frame_metas[first_frame]["start_sample"]
            end_sample = frame_metas[last_frame]["start_sample"] + hop_size
            saliences = [c["salience"] for _, c in group]
            matches = [c["match"] for _, c in group]
            mean_match = float(sum(matches) / len(matches))
            if mean_match < min_match:
                # 谐波匹配得分过低的事件判定为噪声伪峰，不计入实测音高
                continue
            mean_salience = float(sum(saliences) / len(saliences))
            if mean_salience < min_salience:
                # 显著性低于绝对下限的事件判定为背景噪声伪峰
                continue
            events.append({
                "midi": int(midi),
                "name": midi_to_name(midi),
                "start_frame": int(first_frame),
                "end_frame": int(last_frame),
                "start_sample": int(start_sample),
                "end_sample": int(end_sample),
                "mean_salience": mean_salience,
                "mean_match": mean_match,
                "mean_energy": float(sum(saliences) / len(saliences)),
                "weak": False,
            })

    events.sort(key=lambda e: (e["start_sample"], e["midi"]))
    if events:
        peak = max(e["mean_salience"] for e in events)
        if peak > 0:
            for event in events:
                if event["mean_salience"] < weak_ratio * peak:
                    event["weak"] = True
    return events


def active_events_at(events, sample):
    """返回覆盖指定采样序号的音符事件。"""
    return [e for e in events if e["start_sample"] <= sample < e["end_sample"]]
