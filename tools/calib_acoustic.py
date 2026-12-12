"""开发期声学标定：在小样本集上比较候选谱距离对设计缺陷的区分度（不参与运行时）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recitecore.acoustic import (f0_contour, spectral_envelope, envelope_score,
                                 estimate_formants, formant_distance, reading_from_token)
from recitecore.align import align_chars
from recitecore.audio import read_wav
from recitecore.phonology import SR, formants_for_syllable
from recitecore.rules import evaluate_entry
from recitecore.schema import load_entries, load_rules


def smooth(y: np.ndarray, bw: int) -> np.ndarray:
    k = np.ones(max(1, bw)) / max(1, bw)
    return np.convolve(y, k, mode="same")


def forward_log_template(pinyin: str, freqs: np.ndarray, f0m: float) -> np.ndarray:
    f1, f2, f3, nasal = formants_for_syllable(pinyin)
    f = freqs
    e = (f / 700.0 + 1e-6) ** (-0.85)
    for ff, w, g in ((f1, 95.0, 1.15), (f2, 120.0, 0.85), (f3, 170.0, 0.4)):
        e += g * np.exp(-((f - ff) / w) ** 2)
    if nasal:
        e += 0.5 * np.exp(-((f - 260.0) / 80.0) ** 2)
    e = e / max(e.max(), 1e-9)
    roll = np.maximum(f / max(f0m, 60.0), 1.0) ** (-0.35)
    return np.log(e * roll + 1e-8)


def fwd_distance(freqs, env, pinyin, f0m):
    mask = (freqs >= 100) & (freqs <= 3800)
    obs = np.log(env[mask] + 1e-8)
    tpl = forward_log_template(pinyin, freqs[mask], f0m)
    obs = smooth(obs, 12)
    tpl = smooth(tpl, 12)
    a = obs - obs.mean(); b = tpl - tpl.mean()
    corr = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))
    rmse = float(np.sqrt(np.mean((a - b) ** 2)))
    return corr, rmse


def main() -> None:
    d = sys.argv[1] if len(sys.argv) > 1 else "/home/liang/.tmp/ys-demo/input"
    entries = load_entries(d)
    rules = load_rules(d)
    truth = {(t["entry_id"], t["pos"]): t for t in
             map(json.loads, open(Path(d) / "timeline_truth.jsonl", encoding="utf-8"))}
    audio_cache: dict[str, tuple[int, np.ndarray]] = {}
    for e in entries:
        if e.entry_id not in audio_cache:
            audio_cache[e.entry_id] = read_wav(e.audio_path)
        sr, x = audio_cache[e.entry_id]
        al = align_chars(x, e.n, pause_after=set(e.pauses), boundary=e.boundary)
        exp = evaluate_entry(e, rules)
        for ec in exp:
            t = truth.get((e.entry_id, ec.pos))
            is_def = t is not None and (
                (t["audio_reading"]["pinyin"], 0 if t["audio_reading"].get("neutral") else t["audio_reading"]["tone"],
                 t["audio_reading"].get("short"), t["audio_reading"].get("neutral")) !=
                (t["standard"]["pinyin"], 0 if t["standard"].get("neutral") else t["standard"]["tone"],
                 t["standard"].get("short"), t["standard"].get("neutral")))
            if not (is_def or e.polyphonic and any(h.pos == ec.pos for h in e.polyphonic)):
                continue
            a = al[ec.pos]
            if not a.aligned:
                continue
            f0, _ = f0_contour(x, sr, a.start, a.end)
            f0m = float(np.mean(f0)) if len(f0) else 160.0
            fr, env = spectral_envelope(x, sr, a.start, a.end)
            c_exp, r_exp = fwd_distance(fr, env, ec.expected.pinyin, f0m)
            line = f"{e.entry_id} p{ec.pos} {ec.char} exp={ec.expected.token} audio={t['audio_reading']['token'] if t else '?'} def={is_def} cos={envelope_score(fr,env,ec.expected.pinyin):.3f} fwdCorr={c_exp:.3f} fwdRmse={r_exp:.3f} dF={formant_distance(estimate_formants(fr,env),ec.expected.pinyin):.2f}"
            print(line)
            for h in e.polyphonic:
                if h.pos != ec.pos:
                    continue
                for tok in h.candidates:
                    rd = reading_from_token(tok)
                    if rd.pinyin == ec.expected.pinyin:
                        continue
                    c, r = fwd_distance(fr, env, rd.pinyin, f0m)
                    print(f"    cand {tok}: cos={envelope_score(fr,env,rd.pinyin):.3f} fwdCorr={c:.3f} fwdRmse={r:.3f} dF={formant_distance(estimate_formants(fr,env),rd.pinyin):.2f}")


if __name__ == "__main__":
    main()
