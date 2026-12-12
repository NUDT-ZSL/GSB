#!/usr/bin/env python3
"""快速冒烟测试：构造一小段带已知时刻的合成口述，验证分词-对齐链路。

可直接运行 `python tests/test_smoke.py`，也可被 pytest 收集。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pumpalign import audio, phonology  # noqa: E402
from pumpalign.aligner import AlignConfig, align_audio  # noqa: E402
from pumpalign.glossary import Glossary, tokenize_transcript  # noqa: E402
from pumpalign.script_data import build_glossary  # noqa: E402


def _build_fixture():
    glossary = Glossary(build_glossary())
    tokens_text = "三号泵出口压力0.42 MPa，出口压力骤降。"
    tokens = tokenize_transcript(tokens_text, glossary)
    rng = np.random.default_rng(42)
    pieces = []
    schedule = []
    cursor = 0.8
    pieces.append(np.zeros(int(0.8 * audio.SR), dtype=np.float32))
    for tok in tokens:
        reading = tok.readings[0]
        rendered = phonology.render_reading(reading.pinyin, rng=rng, dur_mul=1.0,
                                            voice=0, randomize=False)
        start = cursor + rendered.onset_sample / audio.SR
        end = cursor + rendered.end_sample / audio.SR
        schedule.append((tok.index, tok.surface, start, end))
        pieces.append(rendered.audio)
        gap = np.zeros(int(0.12 * audio.SR), dtype=np.float32)
        pieces.append(gap)
        cursor += len(rendered.audio) / audio.SR + 0.12
    wave = np.concatenate(pieces).astype(np.float32)
    wave = wave / max(np.abs(wave).max(), 1e-6) * 0.9
    return glossary, tokens, wave, schedule


def test_alignment_recovers_known_times():
    glossary, tokens, wave, schedule = _build_fixture()
    result = align_audio(wave, audio.SR, tokens, glossary, AlignConfig(),
                         transcript_text="三号泵出口压力0.42 MPa，出口压力骤降。")
    rows = {r["index"]: r for r in result["rows"]}
    assert len(rows) == len(tokens)
    errors = []
    for index, surface, start, end in schedule:
        row = rows[index]
        err = max(abs(row["start_s"] - start), abs(row["end_s"] - end)) * 1000
        errors.append(err)
    errors = np.array(errors)
    assert (errors <= 150).mean() >= 0.8, errors
    assert np.median(errors) <= 80, errors


def test_tokenizer_covers_every_symbol():
    glossary = Glossary(build_glossary())
    text = "三号泵出口压力0.42 MPa，渗漏、汽蚀正常。"
    tokens = tokenize_transcript(text, glossary)
    covered = set()
    for tok in tokens:
        covered.update(range(tok.start, tok.end))
    missing = [i for i, ch in enumerate(text)
               if ch not in "，、。 \t" and i not in covered]
    assert not missing, missing
    keyword_groups = {t.keyword_group for t in tokens if t.keyword_group}
    assert "井段号" in keyword_groups and "出口压力" in keyword_groups


if __name__ == "__main__":
    try:
        test_tokenizer_covers_every_symbol()
        test_alignment_recovers_known_times()
        print("smoke tests OK")
    except AssertionError as exc:
        print("smoke test FAILED:", exc)
        raise SystemExit(1)
