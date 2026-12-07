"""按固定种子生成可复现的合成振动数据集与空蚀形态参考模板。

生成内容：
1. data/templates/cavitation_templates.json —— 特征频带上下界 + 形态期望能量分布；
2. data/labels/conditions.csv —— 工况标签（含标称采样率）；
3. data/waveforms/<测点>/<工况>/*.npz —— 4 测点 × 4 工况 × 3 通道字段样本，
   含已知主频、转频谐波、轴承噪声与静默/极低能量区间，另含 5 类故意构造的异常波形；
4. data/verify/ —— 已知主频/已知频带能量验收样本、三类退化样本、边界样本与 DFT 探针；
5. data/manifest.json 与 data/verify/verify_manifest.json —— 生成参数与真值账目。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import resolve_path


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------

def generate_templates(cfg: dict[str, Any]) -> dict[str, Any]:
    spec = cfg["template_spec"]
    template_doc = {
        "schema": "cavlab.cavitation_templates/v1",
        "generated_by": "cavlab.generate",
        "seed": cfg["seed"],
        "unit": spec.get("unit", "Hz"),
        "bands": spec["bands"],
        "morphologies": spec["morphologies"],
        "note": "频带首尾相接覆盖 80-8000 Hz；expected_ratio 为各频带占总能量的期望比例",
    }
    path = resolve_path(cfg, "templates")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(template_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return template_doc


# ---------------------------------------------------------------------------
# 信号合成基础件
# ---------------------------------------------------------------------------

def band_id_for_freq(freq_hz: float, bands: list[dict[str, Any]]) -> str:
    for index, band in enumerate(bands):
        low = float(band["lo_hz"])
        high = float(band["hi_hz"])
        if index == len(bands) - 1:
            if low <= freq_hz <= high:
                return band["band_id"]
        elif low <= freq_hz < high:
            return band["band_id"]
    return "OUT_LOW" if freq_hz < float(bands[0]["lo_hz"]) else "OUT_HIGH"


def add_tone(signal: np.ndarray, time_axis: np.ndarray, freq_hz: float,
             amplitude: float, phase: float, components: list[dict[str, Any]] | None = None,
             band_id: str | None = None, bands: list[dict[str, Any]] | None = None) -> np.ndarray:
    signal = signal + amplitude * np.cos(2.0 * np.pi * freq_hz * time_axis + phase)
    if components is not None:
        components.append({
            "freq_hz": float(freq_hz),
            "amplitude": float(amplitude),
            "phase": float(phase),
            "power": float(amplitude ** 2 / 2.0),
            "band_id": band_id or (band_id_for_freq(freq_hz, bands) if bands else "UNKNOWN"),
        })
    return signal


def synth_rotation(time_axis: np.ndarray, fs_hz: float, fundamental_hz: float,
                   base_amplitude: float, decay: float, harmonic_count: int,
                   rng: np.random.Generator, phase_offset: float = 0.0,
                   components: list[dict[str, Any]] | None = None,
                   bands: list[dict[str, Any]] | None = None) -> np.ndarray:
    """叠加转频及其倍频：A_h = base * h^(-decay)，相位随机但由种子决定。"""
    signal = np.zeros_like(time_axis)
    for harmonic in range(1, harmonic_count + 1):
        freq = fundamental_hz * harmonic
        amplitude = base_amplitude * (harmonic ** (-decay))
        phase = float(rng.uniform(0.0, 2.0 * np.pi)) + phase_offset
        signal = add_tone(signal, time_axis, freq, amplitude, phase, components, bands=bands)
    return signal


def synth_band_cavitation(time_axis: np.ndarray, rng: np.random.Generator,
                          template: dict[str, Any], bands: list[dict[str, Any]],
                          cav_power: float, tone_count: int, main_fraction: float,
                          margin_hz: float, phase_offset: float = 0.0,
                          components: list[dict[str, Any]] | None = None) -> np.ndarray:
    """按模板期望能量分布在各特征频带内布置主频成分与若干带内 tones。"""
    signal = np.zeros_like(time_axis)
    expected = np.asarray(template["expected_ratio"], dtype=np.float64)
    weights = expected / expected.sum()
    main_freq = float(template["main_freq_hz"])
    main_band = band_id_for_freq(main_freq, bands)

    for band_index, band in enumerate(bands):
        band_power = float(cav_power * weights[band_index])
        if band_power <= 0.0:
            continue
        low = float(band["lo_hz"]) + margin_hz
        high = float(band["hi_hz"]) - margin_hz
        if high <= low:
            low, high = float(band["lo_hz"]) + 1.0, float(band["hi_hz"]) - 1.0

        if band["band_id"] == main_band:
            main_power = band_power * main_fraction
            main_amplitude = float(np.sqrt(2.0 * main_power))
            main_phase = float(rng.uniform(0.0, 2.0 * np.pi)) + phase_offset
            signal = add_tone(signal, time_axis, main_freq, main_amplitude, main_phase,
                             components, band_id=band["band_id"])
            remaining_power = band_power - main_power
            per_tone_power = remaining_power / tone_count
        else:
            per_tone_power = band_power / tone_count

        for _ in range(tone_count):
            freq = float(rng.uniform(low, high))
            amplitude = float(np.sqrt(2.0 * per_tone_power))
            phase = float(rng.uniform(0.0, 2.0 * np.pi)) + phase_offset
            signal = add_tone(signal, time_axis, freq, amplitude, phase,
                             components, band_id=band["band_id"])
    return signal


def apply_quiet_segments(signal: np.ndarray, fs_hz: float,
                         segments: list[dict[str, Any]]) -> np.ndarray:
    result = signal.copy()
    n_samples = result.shape[0]
    for segment in segments:
        start = int(round(float(segment["start_s"]) * fs_hz))
        count = int(round(float(segment["duration_s"]) * fs_hz))
        end = min(n_samples, start + count)
        result[start:end] *= float(segment["gain"])
    return result


def recipe_truth(components: list[dict[str, Any]], noise_rms: float,
                 bands: list[dict[str, Any]], fs_hz: float) -> dict[str, Any]:
    """根据合成配方解析计算各频带期望能量与占比（验收真值账目）。"""
    nyquist = fs_hz / 2.0
    region_widths: dict[str, float] = {"OUT_LOW": float(bands[0]["lo_hz"])}
    for index, band in enumerate(bands):
        low = float(band["lo_hz"])
        high = float(band["hi_hz"])
        region_widths[band["band_id"]] = high - low if index < len(bands) - 1 else high - low
    region_widths["OUT_HIGH"] = max(0.0, nyquist - float(bands[-1]["hi_hz"]))

    band_energy = {band["band_id"]: 0.0 for band in bands}
    band_energy["OUT_LOW"] = 0.0
    band_energy["OUT_HIGH"] = 0.0
    for component in components:
        band_id = component["band_id"]
        band_energy[band_id] = band_energy.get(band_id, 0.0) + float(component["power"])

    noise_power = float(noise_rms) ** 2
    for region, width in region_widths.items():
        band_energy[region] = band_energy.get(region, 0.0) + noise_power * width / nyquist

    total_power = sum(band_energy.values())
    true_band_energy = [band_energy[band["band_id"]] for band in bands]
    true_ratios = [energy / total_power for energy in true_band_energy]
    return {
        "total_power": float(total_power),
        "true_band_energy": [float(value) for value in true_band_energy],
        "true_ratios": [float(value) for value in true_ratios],
        "region_energy": {key: float(value) for key, value in band_energy.items()},
    }


# ---------------------------------------------------------------------------
# 字段数据集
# ---------------------------------------------------------------------------

def _write_npz(path: Path, **arrays: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **arrays)


def generate_labels(cfg: dict[str, Any]) -> Path:
    path = resolve_path(cfg, "labels")
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"condition_code": "C0_NORMAL", "condition_name": "正常运行", "stage": "检修前基线", "nominal_fs_hz": "16000", "description": "转频及其谐波主导"},
        {"condition_code": "C1_INCIPIENT", "condition_name": "初期空蚀", "stage": "早期疑似", "nominal_fs_hz": "16000", "description": "弱冲击高频能量与转频倍频重叠"},
        {"condition_code": "C2_DEVELOPED", "condition_name": "发展期空蚀", "stage": "计划检修", "nominal_fs_hz": "16000", "description": "特征频带能量显著"},
        {"condition_code": "C3_SEVERE", "condition_name": "剧烈空蚀", "stage": "立即检修", "nominal_fs_hz": "16000", "description": "高频宽带强空蚀特征"},
        {"condition_code": "C_VERIFY", "condition_name": "验收合成样本", "stage": "验收", "nominal_fs_hz": "16000", "description": "已知主频与已知频带能量的核对样本"},
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["condition_code", "condition_name", "stage", "nominal_fs_hz", "description"])
        writer.writeheader()
        writer.writerows(rows)
    return path


def _field_channel_signal(cfg: dict[str, Any], template_doc: dict[str, Any],
                          point: dict[str, Any], condition: dict[str, Any],
                          channel: dict[str, Any], seed: int) -> tuple[np.ndarray, float]:
    gen = cfg["generation"]
    fs_hz = float(cfg["signal"]["fs_hz"])
    n_samples = int(cfg["signal"]["n_samples"])
    time_axis = np.arange(n_samples, dtype=np.float64) / fs_hz
    rng = np.random.default_rng(seed)
    bands = template_doc["bands"]
    template = next(item for item in template_doc["morphologies"] if item["template_id"] == condition["template_id"])
    channel_index = int(channel["channel_id"])
    channel_gain = float(point["channel_gain"][channel_index])
    channel_phase = float(point["channel_phase"][channel_index])
    rotation_scale = float(point["rotation_scale"]) * float(condition["rot_level"])

    components: list[dict[str, Any]] = []
    rotation = synth_rotation(
        time_axis, fs_hz, float(gen["rot_fundamental_hz"]),
        float(gen["rot_amplitude_base"]) * rotation_scale,
        float(gen["rot_amplitude_decay"]), int(gen["rot_harmonic_count"]),
        rng, phase_offset=channel_phase, components=components, bands=bands,
    )
    cavitation = synth_band_cavitation(
        time_axis, rng, template, bands, float(condition["cav_power"]),
        int(gen["band_tone_count"]), float(gen["main_tone_fraction"]),
        float(gen["tone_margin_hz"]), phase_offset=channel_phase, components=components,
    )
    noise = rng.standard_normal(n_samples) * float(condition["noise_rms"])
    signal = channel_gain * (rotation + cavitation + noise)
    signal = apply_quiet_segments(signal, fs_hz, gen["quiet_segments"])

    known_main = float(template["main_freq_hz"]) if float(condition["cav_power"]) > 0 else float(gen["rot_fundamental_hz"])
    return signal, known_main


def generate_field_dataset(cfg: dict[str, Any], template_doc: dict[str, Any]) -> dict[str, Any]:
    gen = cfg["generation"]
    wave_root = resolve_path(cfg, "waveforms")
    wave_root.mkdir(parents=True, exist_ok=True)
    base_seed = int(cfg["seed"])
    t0_base = float(gen["t0_base"])
    manifest_records: list[dict[str, Any]] = []
    file_seq = 0

    for point in gen["points"]:
        for condition in gen["conditions"]:
            for channel in gen["channels"]:
                file_seq += 1
                seed = base_seed + file_seq * 7919
                signal, known_main = _field_channel_signal(
                    cfg, template_doc, point, condition, channel, seed
                )
                fs_hz = float(cfg["signal"]["fs_hz"])
                n_samples = signal.shape[0]
                t0 = t0_base + file_seq * 3600.0
                timestamp = t0 + np.arange(n_samples, dtype=np.float64) / fs_hz
                record_id = f"REC-{point['point_id']}-{condition['condition_code']}-001"
                rel_dir = Path(point["point_id"]) / condition["condition_code"]
                file_name = f"{record_id}_ch{channel['channel_id']}.npz"
                out_path = wave_root / rel_dir / file_name
                _write_npz(
                    out_path,
                    signal=signal.astype(np.float64),
                    fs=np.float64(fs_hz),
                    channel_id=np.int64(channel["channel_id"]),
                    record_id=np.str_(record_id),
                    point_id=np.str_(point["point_id"]),
                    condition_code=np.str_(condition["condition_code"]),
                    t0=np.float64(t0),
                    timestamp=timestamp,
                    known_main_hz=np.float64(known_main),
                    seed=np.int64(seed),
                    source=np.str_("field"),
                )
                manifest_records.append({
                    "file": str(out_path.relative_to(cfg["_root"])),
                    "point_id": point["point_id"],
                    "point_name": point["point_name"],
                    "condition_code": condition["condition_code"],
                    "condition_name": condition["condition_name"],
                    "channel_id": channel["channel_id"],
                    "record_id": record_id,
                    "fs_hz": fs_hz,
                    "n_samples": n_samples,
                    "seed": seed,
                    "template_id": condition["template_id"],
                    "known_main_hz": known_main,
                    "kind": "field",
                })

    # 故意构造的异常波形（校验链路演示）
    for anomaly in gen["anomalies"]:
        file_seq += 1
        seed = base_seed + int(anomaly["seed_offset"]) * 104729
        rng = np.random.default_rng(seed)
        kind = anomaly["kind"]
        fs_hz = float(anomaly.get("fs_hz", cfg["signal"]["fs_hz"]))
        n_samples = int(anomaly.get("n_samples", cfg["signal"]["n_samples"]))
        t0 = t0_base + file_seq * 3600.0
        timestamp = t0 + np.arange(n_samples, dtype=np.float64) / fs_hz
        record_id = anomaly["record_id"]
        rel_dir = Path(anomaly["point_id"]) / anomaly["condition_code"]

        def make_anomaly_signal(length: int, sample_rate: float) -> np.ndarray:
            axis = np.arange(length, dtype=np.float64) / sample_rate
            sig = 0.5 * np.cos(2 * np.pi * 50.0 * axis + rng.uniform(0, 6.28))
            sig += 0.25 * np.cos(2 * np.pi * 125.0 * axis)
            sig += rng.standard_normal(length) * 0.02
            return sig

        def write_one(channel_id: int, length: int, ts: np.ndarray, tag: str = "") -> Path:
            sig = make_anomaly_signal(length, fs_hz)
            file_name = f"{record_id}_ch{channel_id}{tag}.npz"
            out_path = wave_root / rel_dir / file_name
            _write_npz(
                out_path, signal=sig, fs=np.float64(fs_hz),
                channel_id=np.int64(channel_id), record_id=np.str_(record_id),
                point_id=np.str_(anomaly["point_id"]),
                condition_code=np.str_(anomaly["condition_code"]),
                t0=np.float64(t0), timestamp=ts,
                known_main_hz=np.float64(-1.0), seed=np.int64(seed),
                source=np.str_("anomaly"), anomaly_kind=np.str_(kind),
            )
            manifest_records.append({
                "file": str(out_path.relative_to(cfg["_root"])),
                "point_id": anomaly["point_id"],
                "condition_code": anomaly["condition_code"],
                "channel_id": channel_id,
                "record_id": record_id,
                "fs_hz": fs_hz, "n_samples": length, "seed": seed,
                "known_main_hz": None, "kind": f"anomaly:{kind}",
                "expected_reason": _expected_reason(kind),
            })
            return out_path

        if kind == "timestamp_regression":
            bad_ts = timestamp.copy()
            bad_ts[int(n_samples * 0.5):] -= 5.0
            write_one(int(anomaly["channel_id"]), n_samples, bad_ts)
        elif kind == "length_mismatch":
            for channel_id, length in zip(anomaly["channels"], anomaly["channel_lengths"]):
                ts = t0 + np.arange(length, dtype=np.float64) / fs_hz
                write_one(int(channel_id), int(length), ts)
        elif kind == "channel_gap":
            for channel_id in anomaly["channels"]:
                write_one(int(channel_id), n_samples, timestamp)
        else:
            write_one(int(anomaly["channel_id"]), n_samples, timestamp)

    manifest_path = resolve_path(cfg, "manifest")
    manifest_doc = {
        "schema": "cavlab.manifest/v1",
        "seed": base_seed,
        "config": "configs/runtime.json",
        "record_count": len(manifest_records),
        "records": manifest_records,
    }
    manifest_path.write_text(json.dumps(manifest_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest_doc


def _expected_reason(kind: str) -> str:
    return {
        "fs_conflict": "E_FS_CONFLICT",
        "length_short": "E_LENGTH_SHORT",
        "timestamp_regression": "E_TIMESTAMP_REGRESSION",
        "length_mismatch": "E_LENGTH_MISMATCH",
        "channel_gap": "E_CHANNEL_GAP",
    }.get(kind, "E_METADATA_INVALID")


# ---------------------------------------------------------------------------
# 验收数据集
# ---------------------------------------------------------------------------

def _build_verify_case(case: dict[str, Any], cfg: dict[str, Any],
                       template_doc: dict[str, Any]) -> tuple[np.ndarray, dict[str, Any]]:
    vcfg = cfg["generation"]["verify"]
    fs_hz = float(vcfg["fs_hz"])
    n_samples = int(case.get("n_samples", vcfg["n_samples"]))
    rng = np.random.default_rng(int(vcfg["seed"]) + int(case["seed_offset"]) * 100003)
    axis = np.arange(n_samples, dtype=np.float64) / fs_hz
    bands = template_doc["bands"]
    components: list[dict[str, Any]] = []
    signal = np.zeros(n_samples, dtype=np.float64)
    kind = case["kind"]

    if kind == "baseline":
        template = next(item for item in template_doc["morphologies"] if item["template_id"] == case["template_id"])
        main_freq = float(case["main_freq_hz"])
        main_amp = float(case["main_amplitude"])
        signal = add_tone(signal, axis, main_freq, main_amp, 0.0, components, bands=bands)
        main_band = band_id_for_freq(main_freq, bands)
        band_energy = list(case["known_band_energy"])
        main_power = main_amp ** 2 / 2
        band_index = [band["band_id"] for band in bands].index(main_band)
        remaining = band_energy[band_index] - main_power
        if remaining < 0:
            raise ValueError(f"主音功率 {main_power} 超过其所在频带已知能量 {band_energy[band_index]}")
        band_energy[band_index] = remaining
        for band_index, band in enumerate(bands):
            budget = float(band_energy[band_index])
            if budget <= 0:
                continue
            tone_count = int(cfg["generation"]["band_tone_count"])
            per_power = budget / tone_count
            low = float(band["lo_hz"]) + float(cfg["generation"]["tone_margin_hz"])
            high = float(band["hi_hz"]) - float(cfg["generation"]["tone_margin_hz"])
            if high <= low:
                low, high = float(band["lo_hz"]) + 1.0, float(band["hi_hz"]) - 1.0
            for _ in range(tone_count):
                freq = float(rng.uniform(low, high))
                amp = float(np.sqrt(2.0 * per_power))
                signal = add_tone(signal, axis, freq, amp, float(rng.uniform(0, 2 * np.pi)),
                                  components, band_id=band["band_id"])
        for rot in case["rotation"]:
            rot_fundamental = float(cfg["generation"]["rot_fundamental_hz"])
            freq = rot_fundamental * int(rot["harmonic"])
            signal = add_tone(signal, axis, freq, float(rot["amplitude"]),
                              float(rng.uniform(0, 2 * np.pi)), components, bands=bands)
        noise = rng.standard_normal(n_samples) * float(case["noise_rms"])
        signal = signal + noise
        truth = recipe_truth(components, float(case["noise_rms"]), bands, fs_hz)
        truth["main_freq_hz"] = main_freq
        truth["expected_match_template"] = case["template_id"]

    elif kind == "freq_shift":
        signal = add_tone(signal, axis, float(case["tone_freq_hz"]), float(case["tone_amplitude"]),
                          0.4, components, bands=bands)
        noise_rms = float(case["noise_rms"])
        signal = signal + rng.standard_normal(n_samples) * noise_rms
        truth = recipe_truth(components, noise_rms, bands, fs_hz)
        truth["main_freq_hz"] = float(case["tone_freq_hz"])

    elif kind == "silent":
        noise_rms = float(case["noise_rms"])
        signal = rng.standard_normal(n_samples) * noise_rms
        signal = add_tone(signal, axis, float(case["weak_tone_freq_hz"]),
                          float(case["weak_tone_amplitude"]), 0.0, components, bands=bands)
        truth = recipe_truth(components, noise_rms, bands, fs_hz)
        truth["main_freq_hz"] = float(case["weak_tone_freq_hz"])

    elif kind == "rot_interference":
        rot_fundamental = float(case["rot_fundamental_hz"])
        if case.get("rotation"):
            for rot in case["rotation"]:
                freq = rot_fundamental * int(rot["harmonic"])
                signal = add_tone(signal, axis, freq, float(rot["amplitude"]),
                                  float(rng.uniform(0, 2 * np.pi)), components, bands=bands)
        else:
            signal = synth_rotation(
                axis, fs_hz, rot_fundamental, float(case["rot_base_amplitude"]),
                float(case["rot_decay"]), int(case["harmonic_count"]), rng,
                components=components, bands=bands,
            )
        noise_rms = float(case["noise_rms"])
        signal = signal + rng.standard_normal(n_samples) * noise_rms
        truth = recipe_truth(components, noise_rms, bands, fs_hz)
        truth["main_freq_hz"] = float(case["rot_fundamental_hz"])
        truth["expected_match_template"] = "M0_NORMAL_ROT"

    elif kind == "boundary":
        signal = add_tone(signal, axis, float(case["tone_freq_hz"]), float(case["tone_amplitude"]),
                          0.9, components, bands=bands)
        noise_rms = float(case["noise_rms"])
        signal = signal + rng.standard_normal(n_samples) * noise_rms
        truth = recipe_truth(components, noise_rms, bands, fs_hz)
        truth["main_freq_hz"] = float(case["tone_freq_hz"])

    elif kind == "pad_check":
        signal = add_tone(signal, axis, float(case["tone_freq_hz"]), float(case["tone_amplitude"]),
                          0.2, components, bands=bands)
        noise_rms = float(case["noise_rms"])
        signal = signal + rng.standard_normal(n_samples) * noise_rms
        truth = recipe_truth(components, noise_rms, bands, fs_hz)
        truth["main_freq_hz"] = float(case["tone_freq_hz"])
    else:
        raise ValueError(f"未知验收样本类型: {kind}")

    return signal.astype(np.float64), truth


def generate_verify_dataset(cfg: dict[str, Any], template_doc: dict[str, Any]) -> dict[str, Any]:
    vcfg = cfg["generation"]["verify"]
    verify_root = resolve_path(cfg, "verify_waveforms")
    verify_root.mkdir(parents=True, exist_ok=True)
    manifest_cases = []

    for case in vcfg["cases"]:
        signal, truth = _build_verify_case(case, cfg, template_doc)
        case_dir = verify_root / case["case_id"]
        out_path = case_dir / f"{case['case_id']}_ch0.npz"
        timestamp = float(vcfg["seed"]) + np.arange(signal.shape[0], dtype=np.float64) / float(vcfg["fs_hz"])
        _write_npz(
            out_path, signal=signal, fs=np.float64(vcfg["fs_hz"]),
            channel_id=np.int64(0), record_id=np.str_(case["case_id"]),
            point_id=np.str_(case["point_id"]), condition_code=np.str_(case["condition_code"]),
            t0=np.float64(float(vcfg["seed"])), timestamp=timestamp,
            known_main_hz=np.float64(truth["main_freq_hz"]),
            seed=np.int64(int(vcfg["seed"]) + int(case["seed_offset"]) * 100003),
            source=np.str_("verify"), case_kind=np.str_(case["kind"]),
        )
        manifest_cases.append({
            "case_id": case["case_id"],
            "point_id": case["point_id"],
            "condition_code": case["condition_code"],
            "kind": case["kind"],
            "file": str(out_path.relative_to(cfg["_root"])),
            "fs_hz": float(vcfg["fs_hz"]),
            "n_samples": int(signal.shape[0]),
            "truth": truth,
            "recipe": {key: value for key, value in case.items() if key not in ("seed_offset",)},
        })

    # DFT 解析对照探针：短信号，含三个已知频率成分
    probe = vcfg["dft_probe"]
    probe_n = int(probe["n"])
    probe_fs = float(vcfg["fs_hz"])
    probe_rng = np.random.default_rng(int(vcfg["seed"]) + 777)
    probe_axis = np.arange(probe_n, dtype=np.float64) / probe_fs
    probe_signal = np.zeros(probe_n, dtype=np.float64)
    probe_components = []
    for component in probe["components"]:
        probe_signal = add_tone(
            probe_signal, probe_axis, float(component["freq_hz"]),
            float(component["amplitude"]), float(component["phase"]),
        )
        probe_components.append(dict(component))
    probe_signal = probe_signal + probe_rng.standard_normal(probe_n) * float(probe["noise_rms"])
    probe_path = resolve_path(cfg, "dft_probe")
    _write_npz(probe_path, signal=probe_signal, fs=np.float64(probe_fs),
               seed=np.int64(int(vcfg["seed"]) + 777))

    manifest = {
        "schema": "cavlab.verify_manifest/v1",
        "seed": int(vcfg["seed"]),
        "fs_hz": probe_fs,
        "dft_probe": {
            "file": str(probe_path.relative_to(cfg["_root"])),
            "n": probe_n,
            "noise_rms": float(probe["noise_rms"]),
            "components": probe_components,
        },
        "cases": manifest_cases,
    }
    manifest_path = resolve_path(cfg, "verify_manifest")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def generate_all(cfg: dict[str, Any]) -> dict[str, Any]:
    template_doc = generate_templates(cfg)
    labels_path = generate_labels(cfg)
    field_manifest = generate_field_dataset(cfg, template_doc)
    verify_manifest = generate_verify_dataset(cfg, template_doc)
    return {
        "templates": template_doc,
        "labels": labels_path,
        "field_manifest": field_manifest,
        "verify_manifest": verify_manifest,
    }
