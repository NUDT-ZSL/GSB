#!/usr/bin/env python3
"""确定性生成测试数据集：频谱片段、指向角、模型参数、干扰源清单、方向图、人工标注。

用法: python3 make_data.py [--out data]
重复执行生成完全一致的数据（固定随机种子）。
"""

import argparse
import csv
import json
import os
from datetime import datetime, timedelta

import numpy as np

BASE_TIME = datetime(2026, 11, 30, 20, 0, 0)
N_CHAN = 128
FREQ = 1150.0 + np.arange(N_CHAN) * (500.0 / N_CHAN)

CATALOG = {
    "version": "1.0.0",
    "sources": [
        {"source_id": "RFI_NAV", "name": "机场导航雷达谐波", "shape": "narrowband",
         "band_mhz": [1420.0, 1425.0], "azimuth_deg": [52.0, 68.0]},
        {"source_id": "RFI_RADAR", "name": "气象雷达", "shape": "broadband",
         "band_mhz": [1200.0, 1300.0], "azimuth_deg": [235.0, 265.0]},
        {"source_id": "RFI_SAT", "name": "卫星下行链路", "shape": "ripple",
         "band_mhz": [1500.0, 1580.0], "azimuth_deg": [85.0, 145.0]},
    ],
}

PATTERN = {"version": "1.0", "hpbw_deg": 2.0,
           "sidelobe_level_db": -20.0, "backlobe_level_db": -35.0}

MODELS = [
    {"name": "model_a", "version": "1.0.0", "schema": 1,
     "feature_names": ["log10_peak_to_median", "narrowband_occupancy",
                       "slope_per_100mhz", "ripple", "kurtosis"],
     "weights": [2.6, 2.0, 0.0, 0.0, 0.02], "bias": -2.9,
     "compatible_catalog_versions": ["1.0.0"]},
    {"name": "model_b", "version": "1.1.0", "schema": 1,
     "feature_names": ["log10_peak_to_median", "narrowband_occupancy",
                       "slope_per_100mhz", "ripple", "kurtosis"],
     "weights": [0.8, 8.0, 0.6, 40.0, 0.0], "bias": -1.8,
     "compatible_catalog_versions": ["1.0.0"]},
    {"name": "model_c", "version": "2.0.0", "schema": 1,
     "feature_names": ["log10_peak_to_median", "narrowband_occupancy",
                       "slope_per_100mhz", "ripple", "kurtosis"],
     "weights": [1.5, 3.0, 0.4, 1.0, 0.01], "bias": -2.0,
     "compatible_catalog_versions": ["1.0.0"]},
]


def astro_continuum(rng, slope):
    base = 10.0 * (FREQ / 1400.0) ** slope
    return base * np.clip(rng.normal(1.0, 0.05, N_CHAN), 0.2, None)


def add_spike(inten, f0, factor, width_ch=1.5):
    med = np.median(inten)
    sigma = width_ch * (FREQ[1] - FREQ[0])
    return inten + med * factor * np.exp(-0.5 * ((FREQ - f0) / sigma) ** 2)


def build_segments(rng):
    """返回 [(segment_id, kind, az_deg, intensity, valid, true_label, true_source)]"""
    segs = []

    def astro(sid, az, slope=None):
        s = rng.uniform(-0.8, 0.3) if slope is None else slope
        segs.append([sid, "astro", az, astro_continuum(rng, s),
                     np.ones(N_CHAN, dtype=int), "ASTRO", "-"])

    for k in range(1, 9):
        astro(f"astro_{k:02d}", 100.0 + k * 7.0)

    for k, factor in [(1, 45.0), (2, 60.0), (3, 70.0)]:
        i = astro_continuum(rng, rng.uniform(-0.5, 0.2))
        i = add_spike(i, rng.uniform(1420.5, 1424.5), factor)
        segs.append([f"rfi_nav_{k:02d}", "nav_strong", 45.0, i,
                     np.ones(N_CHAN, dtype=int), "RFI", "RFI_NAV"])
    for k, factor in [(4, 15.0), (5, 17.0), (6, 19.0)]:
        i = astro_continuum(rng, rng.uniform(-0.5, 0.2))
        i = add_spike(i, rng.uniform(1420.5, 1424.5), factor)
        segs.append([f"rfi_nav_{k:02d}", "nav_moderate", 45.0, i,
                     np.ones(N_CHAN, dtype=int), "RFI", "RFI_NAV"])

    for k in range(1, 5):
        i = astro_continuum(rng, rng.uniform(-0.5, 0.2)) * 0.3
        band = (FREQ >= 1200.0) & (FREQ <= 1300.0)
        i[band] = np.median(i) * 8.0 * np.clip(
            rng.normal(1.0, 0.1, int(band.sum())), 0.5, None)
        valid = np.ones(N_CHAN, dtype=int)
        if k == 3:
            drop = rng.choice(N_CHAN, size=8, replace=False)
            valid[drop] = 0  # 少量缺失频点（低于 E_101 容忍度）
        segs.append([f"rfi_rad_{k:02d}", "radar", 230.0, i, valid, "RFI", "RFI_RADAR"])

    for k in range(1, 3):
        i = astro_continuum(rng, rng.uniform(-0.5, 0.2))
        band = (FREQ >= 1500.0) & (FREQ <= 1580.0)
        i[band] *= 1.0 + 0.4 * np.sin(2.0 * np.pi * FREQ[band] / 25.0)
        if k == 1:
            i[60:64] = 0.0  # 零强度频点：特征计算须显式跳过并计数
        segs.append([f"rfi_sat_{k:02d}", "sat", 110.0, i,
                     np.ones(N_CHAN, dtype=int), "RFI", "RFI_SAT"])

    i = add_spike(astro_continuum(rng, 0.1), 1350.0, 6.0)
    segs.append(["amb_01", "ambiguous", 300.0, i,
                 np.ones(N_CHAN, dtype=int), "ASTRO", "-"])
    i = add_spike(astro_continuum(rng, -0.2), 1422.0, 9.0, width_ch=1.0)
    segs.append(["amb_02", "ambiguous", 50.0, i,
                 np.ones(N_CHAN, dtype=int), "RFI", "RFI_NAV"])

    i = astro_continuum(rng, -0.3)
    valid = np.ones(N_CHAN, dtype=int)
    drop = rng.choice(N_CHAN, size=int(N_CHAN * 0.3), replace=False)
    valid[drop] = 0
    segs.append(["err_miss_01", "missing", 150.0, i, valid, "ASTRO", "-"])

    segs.append(["err_time_01", "no_pointing", 160.0, astro_continuum(rng, 0.0),
                 np.ones(N_CHAN, dtype=int), "ASTRO", "-"])
    return segs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    args = ap.parse_args()
    out = args.out
    rng = np.random.default_rng(42)
    segs = build_segments(rng)

    os.makedirs(os.path.join(out, "spectra"), exist_ok=True)
    os.makedirs(os.path.join(out, "models"), exist_ok=True)

    for sid, _kind, _az, inten, valid, _tl, _ts in segs:
        np.savez(os.path.join(out, "spectra", f"{sid}.npz"),
                 freq_mhz=FREQ, intensity=inten, valid=valid)

    # 观测时刻：第 i 个片段占 [i*60, i*60+12] 秒；err_time_01 放在指向覆盖之外
    seg_rows, pointing_az = [], {}
    for idx, (sid, _kind, az, _i, _v, _tl, _ts) in enumerate(segs):
        t0 = 6000 if sid == "err_time_01" else idx * 60
        seg_rows.append((sid, BASE_TIME + timedelta(seconds=t0),
                         BASE_TIME + timedelta(seconds=t0 + 12)))
        pointing_az[sid] = (az, t0)

    with open(os.path.join(out, "segments.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["segment_id", "start_time", "end_time"])
        for sid, t0, t1 in seg_rows:
            w.writerow([sid, t0.isoformat(), t1.isoformat()])

    # 指向角：1 Hz，覆盖前 1500 秒（err_time_01 的时段无覆盖）
    az_of = {t0: az for _sid, (az, t0) in pointing_az.items()}
    with open(os.path.join(out, "pointing.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["timestamp", "az_deg", "el_deg"])
        for t in range(0, 1501):
            seg_t0 = (t // 60) * 60
            if seg_t0 in az_of and t - seg_t0 <= 12:
                az = az_of[seg_t0] + 0.05 * (t - seg_t0)
            else:
                az = 100.0 + 0.02 * t
            ts = (BASE_TIME + timedelta(seconds=t)).isoformat()
            w.writerow([ts, f"{az:.4f}", f"{45.0 + 0.001 * t:.4f}"])

    for m in MODELS:
        with open(os.path.join(out, "models", f"{m['name']}.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(m, fh, indent=2, sort_keys=True, ensure_ascii=False)
            fh.write("\n")

    for name, obj in [("rfi_catalog.json", CATALOG), ("antenna_pattern.json", PATTERN)]:
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
            fh.write("\n")

    with open(os.path.join(out, "labels.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["segment_id", "true_label", "true_source"])
        for sid, _kind, _az, _i, _v, tl, ts in segs:
            w.writerow([sid, tl, ts])

    print(f"已生成 {len(segs)} 个片段到 {out}/")


if __name__ == "__main__":
    main()
