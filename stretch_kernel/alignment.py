"""单声道语音与逐词标注装载校验。

校验项:
- 采样率一致
- 词区间起止单调、落在有效采样范围内
- 词与词之间无交叉重叠
- 首尾缺失 (编号 0 或末词) 同样判 E_ALIGN
任何问题都返回 E_ALIGN 并列出问题词编号与两侧取值, 不带病伸缩。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from .config import E_ALIGN, E_PARAM, OK


@dataclass
class LoadedAudio:
    pcm: np.ndarray
    sample_rate: int
    source: str


def load_mono(path: str | Path) -> LoadedAudio:
    """读取 PCM 音频并强制转为单声道 float64。"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"音频不存在: {path}")
    data, sr = sf.read(str(path), dtype="float64", always_2d=True)
    mono = data.mean(axis=1)
    return LoadedAudio(pcm=mono, sample_rate=int(sr), source=str(path))


def validate_annotations(pcm: np.ndarray,
                         sample_rate: int,
                         words: list[dict],
                         expected_sr: int | None = None) -> dict:
    """校验逐词标注。

    每个词 dict 需含 index / start / end (采样点, 半开区间 [start, end))。
    返回 {"code": OK|E_ALIGN|E_PARAM, "problems": [...]}。
    """
    problems: list[dict] = []
    n = int(pcm.shape[0])

    if expected_sr is not None and int(sample_rate) != int(expected_sr):
        problems.append({
            "type": "sample_rate_mismatch",
            "index": -1,
            "found": int(sample_rate),
            "expected": int(expected_sr),
        })

    if not words:
        problems.append({"type": "empty_annotation", "index": -1, "start": None, "end": None})
        return {"code": E_ALIGN, "problems": problems}

    valid_n = max(n - 1, 0)
    prev_end = None
    prev_index = None
    for pos, w in enumerate(words):
        idx = w.get("index", pos)
        start = w.get("start")
        end = w.get("end")

        if start is None or end is None:
            problems.append({
                "type": "missing_boundary", "index": idx,
                "start": start, "end": end,
                "prev_end": prev_end, "next_start": None,
            })
            continue
        start, end = int(start), int(end)

        # 首尾缺失 / 越界
        if pos == 0 and start != 0:
            problems.append({
                "type": "head_gap", "index": idx,
                "start": start, "end": end, "prev_end": None,
            })
        if pos == len(words) - 1 and end != n:
            problems.append({
                "type": "tail_gap", "index": idx,
                "start": start, "end": end,
                "valid_end": n,
            })
        if start < 0 or end < 0 or start > valid_n or end > n:
            problems.append({
                "type": "out_of_range", "index": idx,
                "start": start, "end": end,
                "valid_range": [0, n],
            })
        if end <= start:
            problems.append({
                "type": "reversed_interval", "index": idx,
                "start": start, "end": end,
            })
        if prev_end is not None and start < prev_end:
            problems.append({
                "type": "overlap", "index": idx,
                "start": start, "end": end,
                "prev_index": prev_index, "prev_end": prev_end,
            })
        if prev_end is not None and start < prev_end:
            pass  # 已记录 overlap
        prev_end = end
        prev_index = idx

    code = E_ALIGN if problems else OK
    return {"code": code, "problems": problems}


def make_bad_annotation_example(clip_words: list, n_samples: int) -> list[dict]:
    """构造一份含越界、倒序、重叠问题的标注, 供 E_ALIGN 演示。"""
    bad = [
        {"index": 0, "start": clip_words[0].start, "end": clip_words[0].end},
        {"index": 1, "start": clip_words[1].end, "end": clip_words[1].start},  # 倒序
        {"index": 2, "start": clip_words[0].end - 50, "end": clip_words[2].end},  # 与词0重叠
        {"index": 3, "start": clip_words[3].start, "end": n_samples + 200},  # 越界
    ]
    return bad


def problem_summary(problems: list[dict]) -> str:
    """把问题列表压成一行可读摘要。"""
    parts = []
    for p in problems:
        idx = p.get("index")
        if p["type"] == "sample_rate_mismatch":
            parts.append(f"采样率不一致 found={p['found']} expected={p['expected']}")
        elif p["type"] == "out_of_range":
            parts.append(f"词{idx}越界 start={p['start']} end={p['end']} 有效={p['valid_range']}")
        elif p["type"] == "reversed_interval":
            parts.append(f"词{idx}倒序 start={p['start']} end={p['end']}")
        elif p["type"] == "overlap":
            parts.append(
                f"词{idx}与词{p['prev_index']}重叠 start={p['start']} prev_end={p['prev_end']}"
            )
        elif p["type"] == "head_gap":
            parts.append(f"首部缺失 词{idx} start={p['start']} 期望0")
        elif p["type"] == "tail_gap":
            parts.append(f"尾部缺失 词{idx} end={p['end']} 期望{p['valid_end']}")
        else:
            parts.append(f"词{idx} {p['type']} {p.get('start')}->{p.get('end')}")
    return "; ".join(parts)


# E_PARAM 仅供外部参数校验复用, 保持导入集中
__all__ = [
    "LoadedAudio",
    "load_mono",
    "validate_annotations",
    "make_bad_annotation_example",
    "problem_summary",
    "E_PARAM",
]
