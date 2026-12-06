#!/usr/bin/env python3
"""验收脚本：对照合成样本真值核对标签正确率与边界偏差，
检查弱信噪比片段的复核区间落点，并验证同配置重跑逐字段一致。"""
from __future__ import annotations

import json
import os
import tempfile

from soundscape.cli import read_wav_mono
from soundscape.pipeline import E_OK, analyze, load_config
from soundscape.store import Store, file_sha1

BOUNDARY_TOL_SEC = 0.25   # 边界偏差不计入标签正确率的保护带
BOUNDARY_PASS_SEC = 0.30  # 边界偏差合格阈值
ACC_PASS = 0.95           # 标签正确率合格阈值


def load_truth(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def label_accuracy(truth_chords, segments, total_dur, sr_grid=0.01):
    """在 10ms 网格上比较标签，边界保护带内不计。"""
    n = int(total_dur / sr_grid)
    correct = counted = 0
    for i in range(n):
        t = (i + 0.5) * sr_grid
        if any(abs(t - c["end_sec"]) < BOUNDARY_TOL_SEC for c in truth_chords[:-1]):
            continue
        truth = next((c["label"] for c in truth_chords
                      if c["start_sec"] <= t < c["end_sec"]), None)
        est = next((s["label"] for s in segments
                    if s["start_sec"] <= t < s["end_sec"]), None)
        if truth is None:
            continue
        counted += 1
        if est == truth:
            correct += 1
    return correct / max(1, counted), counted


def boundary_deviation(truth_chords, segments):
    """每个真值内部边界找最近的估计边界，返回偏差列表。"""
    est_bounds = [s["start_sec"] for s in segments[1:]]
    deviations = []
    for chord in truth_chords[:-1]:
        tb = chord["end_sec"]
        if not est_bounds:
            deviations.append(None)
            continue
        nearest = min(est_bounds, key=lambda b: abs(b - tb))
        deviations.append(abs(nearest - tb))
    return deviations


def check_determinism(wav, config):
    """同录音同配置重跑两次，分段与复核结果须逐字段一致。"""
    samples, sr = read_wav_mono(wav)
    with tempfile.TemporaryDirectory() as tmp:
        rows_per_run = []
        for _ in range(2):
            db_path = os.path.join(tmp, "det.db")
            store = Store(db_path)
            rec_id = store.upsert_recording(wav, file_sha1(wav), sr, len(samples))
            cfg_id = store.upsert_config(config)
            result = analyze(samples, sr, config)
            run_id = store.create_run(rec_id, cfg_id, result["code"])
            if result["code"] == E_OK:
                store.save_segments(run_id, result["segments"])
                store.save_reviews(run_id, result["reviews"])
            rows_per_run.append((store.fetch_segments(run_id),
                                 store.fetch_reviews(run_id)))
            store.close()
    return rows_per_run[0] == rows_per_run[1]


def main():
    config = load_config("config.json")
    all_ok = True

    for name in ("garden_morning", "night_crickets"):
        wav = f"data/{name}.wav"
        truth = load_truth(f"data/{name}.truth.json")
        samples, sr = read_wav_mono(wav)
        result = analyze(samples, sr, config)
        assert result["code"] == E_OK, f"{name}: 分析失败 {result['code']}"
        segments = result["segments"]

        acc, counted = label_accuracy(truth["chords"], segments,
                                      len(samples) / sr)
        deviations = boundary_deviation(truth["chords"], segments)
        valid = [d for d in deviations if d is not None]
        max_dev = max(valid) if valid else float("inf")
        mean_dev = sum(valid) / len(valid) if valid else float("inf")

        print(f"[{name}] 标签正确率: {acc:.3f} ({counted} 个采样点)")
        print(f"[{name}] 边界偏差: 平均 {mean_dev:.3f}s, 最大 {max_dev:.3f}s")
        ok = acc >= ACC_PASS and max_dev <= BOUNDARY_PASS_SEC

        for region in truth.get("low_snr_regions", []):
            hit = any(r["start_sec"] < region["end_sec"]
                      and r["end_sec"] > region["start_sec"]
                      for r in result["reviews"])
            print(f"[{name}] 弱信噪比段 [{region['start_sec']},"
                  f" {region['end_sec']}] 复核落点: {'命中' if hit else '未命中'}")
            ok = ok and hit

        det = check_determinism(wav, config)
        print(f"[{name}] 同配置重跑逐字段一致: {'是' if det else '否'}")
        ok = ok and det
        all_ok = all_ok and ok
        print(f"[{name}] 验收: {'通过' if ok else '未通过'}")

    # E_NOSIGNAL 验收
    samples, sr = read_wav_mono("data/silent_wind.wav")
    result = analyze(samples, sr, config)
    nosignal_ok = result["code"] == "E_NOSIGNAL" and result["energy"]["rms"] > 0
    print(f"[silent_wind] E_NOSIGNAL: code={result['code']}"
          f" rms={result['energy']['rms']:.6f}"
          f" -> {'通过' if nosignal_ok else '未通过'}")
    all_ok = all_ok and nosignal_ok

    print("总体验收:", "通过" if all_ok else "未通过")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
