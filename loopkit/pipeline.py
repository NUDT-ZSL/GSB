"""端到端处理管线：配置 -> 段落切分/拍长估计 -> 相位声码器 ->
相位对齐 -> 互补淡化 -> 增益求解/限幅 -> 环形装配 -> 残差检测 -> 产物与快照。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import detect_joint_phase, section_beat_seconds, target_beat_samples
from .assembly import build_ring, shift_fragment
from .cache import UnitCache
from .config_util import canonical_json, config_signature, ensure_dir, resolve_path, short_hash
from .gains import solve_section_gain
from .pcmio import (
    file_sha256,
    read_int16_pcm,
    write_f32_raw,
    write_int16_pcm,
    write_wav_int16,
)
from .phase_vocoder import PV_VERSION, estimate_f0, phase_vocoder_stretch
from .records import append_round
from .residual import scan_residuals
from .windows import raised_cosine_crossfade, fade_length_samples

TRACK_IDS = ["drums", "bass", "keys"]
TRACK_PATH_KEYS = {"drums": "drums_pcm", "bass": "bass_pcm", "keys": "keys_pcm"}


def _write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def run_pipeline(
    cfg: dict,
    *,
    output_dir: str | Path | None = None,
    cache_dir: str | Path | None = None,
    use_cache: bool = True,
    force_recompute: bool = False,
    write_record: bool = False,
    record_note: str = "",
) -> dict[str, Any]:
    root = Path(cfg["_root"])
    sr = int(cfg["sample_rate"])
    tol = cfg["tolerances"]
    pv_cfg = cfg["phase_vocoder"]
    n_fft = int(pv_cfg["n_fft"])
    hop = int(pv_cfg["hop"])
    beat_samples = target_beat_samples(cfg)
    target_beat_seconds = float(cfg["target"]["bar_seconds"]) / int(cfg["target"]["beats_per_bar"])

    out_dir = Path(output_dir) if output_dir else resolve_path(cfg, cfg["paths"]["output_dir"])
    cache_path = Path(cache_dir) if cache_dir else resolve_path(cfg, cfg["paths"]["cache_dir"])
    record_path = resolve_path(cfg, cfg["paths"]["record_path"])
    ensure_dir(out_dir / "stretched")
    ensure_dir(out_dir / "loops")
    ensure_dir(out_dir / "fades")
    ensure_dir(out_dir / "tables")

    cache = UnitCache(cache_path, enabled=use_cache, force=force_recompute)

    # ---- 载入三轨整数 PCM 与正弦段 ----
    tracks: dict[str, np.ndarray] = {}
    file_hashes: dict[str, str] = {}
    for tid in TRACK_IDS:
        path = resolve_path(cfg, cfg["paths"][TRACK_PATH_KEYS[tid]])
        tracks[tid] = read_int16_pcm(path)
        file_hashes[tid] = file_sha256(path)
    sine_path = resolve_path(cfg, cfg["paths"]["sine_pcm"])
    sine_x = read_int16_pcm(sine_path)
    sine_hash = file_sha256(sine_path)

    markers_path = resolve_path(cfg, cfg["paths"]["injected_markers"])
    markers = json.loads(markers_path.read_text(encoding="utf-8")) if markers_path.exists() else {"sections": []}
    injected_by_id = {s["id"]: s for s in markers.get("sections", [])}

    sections = cfg["sections"]
    sec_ids = [s["id"] for s in sections]

    # ---- 1+2. 逐段切分、拍长估计、相位声码器伸缩 ----
    stretched: dict[str, dict[str, np.ndarray]] = {tid: {} for tid in TRACK_IDS}
    stretch_keys: dict[tuple[str, str], str] = {}
    section_rows: list[dict] = []
    gains_by_sid: dict[str, dict] = {}

    grid_cursor = 0
    for sec_index, sec in enumerate(sections):
        sid = sec["id"]
        raw_start = int(sec["start_sample"])
        raw_end = int(sec["end_sample"])
        raw_len = raw_end - raw_start
        n_beats = int(sec["bars"]) * int(sec["beats_per_bar"])

        est_beat_seconds = section_beat_seconds(sec, sr)
        alpha = target_beat_seconds / est_beat_seconds
        remap_len = int(round(n_beats * beat_samples))
        injected = injected_by_id.get(sid, {})
        inj_beat = float(injected.get("beat_seconds", est_beat_seconds))
        beat_error_rel = abs(est_beat_seconds - inj_beat) / inj_beat

        for tid in TRACK_IDS:
            slice_x = tracks[tid][raw_start:raw_end]
            if len(slice_x) != raw_len:
                raise RuntimeError(f"音轨 {tid} 长度不足，无法切分段落 {sid}")
            key_payload = {
                "pv_version": PV_VERSION,
                "kind": "stretch",
                "track": tid,
                "section": sec,
                "source_file_sha": file_hashes[tid],
                "raw_start": raw_start,
                "raw_end": raw_end,
                "alpha": alpha,
                "target_len": remap_len,
                "n_fft": n_fft,
                "hop": hop,
                "sample_rate": sr,
            }
            key = short_hash(key_payload)
            stretch_keys[(sid, tid)] = key
            arr = cache.get_array(
                f"stretch:{sid}:{tid}",
                key,
                lambda slice_x=slice_x, alpha=alpha, remap_len=remap_len: phase_vocoder_stretch(
                    slice_x, alpha, n_fft=n_fft, hop=hop, target_len=remap_len
                ),
            )
            stretched[tid][sid] = arr
            write_int16_pcm(out_dir / "stretched" / f"{sid}_{tid}.pcm", arr)

        stem = sum(stretched[tid][sid] for tid in TRACK_IDS)
        gain_key = short_hash(
            {
                "kind": "gain",
                "section": sec,
                "stretch_keys": {tid: stretch_keys[(sid, tid)] for tid in TRACK_IDS},
                "target": cfg["target"],
            }
        )
        gain_info = cache.get_json(
            f"gain:{sid}",
            gain_key,
            lambda stem=stem: solve_section_gain(
                stem,
                float(cfg["target"]["target_level_dbfs"]),
                float(cfg["target"]["peak_ceiling"]),
                int(cfg["target"]["level_window_samples"]),
                int(cfg["target"]["level_hop_samples"]),
            ),
        )
        gains_by_sid[sid] = gain_info

        grid_start = grid_cursor
        grid_cursor += n_beats * beat_samples
        section_rows.append(
            {
                "id": sid,
                "label": sec.get("label", ""),
                "raw_start_sample": raw_start,
                "raw_end_sample": raw_end,
                "raw_length_samples": raw_len,
                "bars": int(sec["bars"]),
                "beats_per_bar": int(sec["beats_per_bar"]),
                "n_beats": n_beats,
                "marked_beat_seconds": float(sec["marked_beat_seconds"]),
                "estimated_beat_seconds": est_beat_seconds,
                "estimated_beat_samples": est_beat_seconds * sr,
                "injected_beat_seconds": inj_beat,
                "injected_beat_samples": float(injected.get("beat_samples", est_beat_seconds * sr)),
                "beat_error_rel": beat_error_rel,
                "stretch_alpha": alpha,
                "remapped_length_samples": remap_len,
                "remap_start_sample": grid_start,
                "remap_end_sample": grid_start + remap_len,
                "gain": gain_info["gain"],
                "limiter_engaged": gain_info["limiter_engaged"],
                "limiter_activation_count": gain_info["limiter_activation_count"],
            }
        )

    # ---- 2b. 纯正弦校验段伸缩与基频偏差 ----
    sine_freq = float(cfg["sine_check"]["frequency_hz"])
    sine_alpha = float(cfg["sine_check"]["stretch_alpha"])
    sine_target_len = int(round(len(sine_x) * sine_alpha))
    f0_input = estimate_f0(sine_x, sr, f_guess=sine_freq)
    sine_key = short_hash(
        {
            "pv_version": PV_VERSION,
            "kind": "sine",
            "source_file_sha": sine_hash,
            "frequency_hz": sine_freq,
            "alpha": sine_alpha,
            "target_len": sine_target_len,
            "n_fft": n_fft,
            "hop": hop,
        }
    )
    sine_y = cache.get_array(
        "stretch:__SINE__",
        sine_key,
        lambda: phase_vocoder_stretch(sine_x, sine_alpha, n_fft=n_fft, hop=hop, target_len=sine_target_len),
    )
    f0_output = estimate_f0(sine_y, sr, f_guess=sine_freq)
    sine_dev_rel = abs(f0_output - sine_freq) / sine_freq
    write_int16_pcm(out_dir / "stretched" / "sine_check_stretched.pcm", sine_y)
    write_wav_int16(out_dir / "stretched" / "sine_check_stretched.wav", sine_y, sr)
    sine_info = {
        "file": cfg["paths"]["sine_pcm"],
        "frequency_hz": sine_freq,
        "f0_input_hz": f0_input,
        "f0_output_hz": f0_output,
        "stretch_alpha": sine_alpha,
        "input_samples": int(len(sine_x)),
        "output_samples": int(len(sine_y)),
        "f0_deviation_rel": sine_dev_rel,
        "within_tolerance": bool(sine_dev_rel <= float(tol["sine_pitch_rel"])),
    }

    # ---- 3+4. 接合计划、相位差修正、互补淡化窗 ----
    joint_by_pair = {(j["from_section"], j["to_section"]): j for j in cfg["joints"]}
    linear_joint_ids: list[str] = []
    for k in range(len(sec_ids) - 1):
        linear_joint_ids.append(joint_by_pair[(sec_ids[k], sec_ids[k + 1])]["id"])
    wrap_joint = next(
        (j for j in cfg["joints"] if j.get("wrap") or (j["from_section"] == sec_ids[-1] and j["to_section"] == sec_ids[0])),
        cfg["joints"][-1],
    )
    wrap_joint_id = wrap_joint["id"]

    head_len = int(cfg["analysis"]["phase_window_beats"]) * beat_samples
    energy_win = int(cfg["analysis"]["onset_env_window"])
    fade_tables: dict[str, dict] = {}
    joint_rows: list[dict] = []
    shifts: dict[str, dict[str, int]] = {tid: {} for tid in TRACK_IDS}

    for joint in cfg["joints"]:
        jid = joint["id"]
        to_sid = joint["to_section"]
        from_sid = joint["from_section"]
        ratio = float(joint["fade_ratio"])
        f_len = fade_length_samples(ratio, beat_samples)
        w_out, w_in = raised_cosine_crossfade(f_len)
        weight_sum_err = float(np.max(np.abs(w_out + w_in - 1.0)))
        fade_tables[jid] = {"F": f_len, "w_out": w_out, "w_in": w_in, "ratio": ratio}

        np.savez_compressed(
            out_dir / "fades" / f"{jid}_weights.npz",
            k=np.arange(f_len),
            w_out=w_out,
            w_in=w_in,
            weight_sum=w_out + w_in,
        )
        with open(out_dir / "fades" / f"{jid}_weights.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["k", "w_out", "w_in", "weight_sum"])
            for k in range(f_len):
                writer.writerow([k, f"{w_out[k]:.12f}", f"{w_in[k]:.12f}", f"{w_out[k] + w_in[k]:.18f}"])

        phase_key = short_hash(
            {
                "kind": "joint_phase",
                "joint": joint,
                "beat_samples": beat_samples,
                "head_len": head_len,
                "energy_win": energy_win,
                "drum_stretch_key": stretch_keys[(to_sid, "drums")],
                "bass_stretch_key": stretch_keys[(to_sid, "bass")],
            }
        )
        drum_head = stretched["drums"][to_sid][:head_len]
        bass_head = stretched["bass"][to_sid][:head_len]
        phase = cache.get_json(
            f"phase:{jid}",
            phase_key,
            lambda drum_head=drum_head, bass_head=bass_head: detect_joint_phase(
                drum_head, bass_head, beat_samples, energy_win=energy_win, sample_rate=sr
            ),
        )
        phi_d = float(phase["drum_phase_samples"])
        phi_b = float(phase["bass_phase_samples"])
        # 鼓轨作为节奏参考，其downbeat由重映射网格（段起点=统一拍网格）锚定；
        # 相位差 Δ=φb−φd 给出贝斯相对鼓的滞后，故贝斯片段起始偏移取 -round(Δ)。
        # 峰位绝对相位中含包络/声码器公共定时偏差，不用于移动参考轨。
        delta = float(phase["phase_diff_samples"])
        common_offset = 0
        bass_total_offset = int(-round(delta))
        bass_relative = int(bass_total_offset - common_offset)
        phase["common_fragment_offset_samples"] = common_offset
        phase["bass_relative_offset_samples"] = bass_relative
        phase["applied_bass_offset_samples"] = bass_total_offset
        phase["groundtruth_scaled_diff_samples"] = _expected_scaled_diff(markers, to_sid, section_rows)

        shifts["drums"][to_sid] = common_offset
        shifts["keys"][to_sid] = common_offset
        shifts["bass"][to_sid] = bass_total_offset

        joint_rows.append(
            {
                "id": jid,
                "from_section": from_sid,
                "to_section": to_sid,
                "wrap": bool(joint.get("wrap", jid == wrap_joint_id)),
                "fade_ratio": ratio,
                "fade_length_samples": f_len,
                "weight_sum_max_error": weight_sum_err,
                "phase": phase,
            }
        )

    # 校验每个段落恰好作为一个接合的 incoming。
    incoming = [j["to_section"] for j in cfg["joints"]]
    if sorted(incoming) != sorted(sec_ids):
        raise RuntimeError(f"接合 incoming 覆盖与段落不一致: {incoming} vs {sec_ids}")

    # ---- 5+装配. 施加逐段增益并构建环形循环 ----
    gained_frags: dict[str, list[np.ndarray]] = {}
    for tid in TRACK_IDS:
        gained_frags[tid] = [
            stretched[tid][sid] * float(gains_by_sid[sid]["gain"]) for sid in sec_ids
        ]

    loops, layout = build_ring(
        gained_frags,
        sec_ids,
        linear_joint_ids,
        wrap_joint_id,
        fade_tables,
        shifts,
    )
    mix = sum(loops[tid] for tid in TRACK_IDS)
    loops["mix"] = mix

    global_peak = max(float(np.max(np.abs(loops[tid]))) for tid in TRACK_IDS + ["mix"])
    master_gain = min(1.0, 0.99 / global_peak) if global_peak > 0 else 1.0
    if master_gain < 1.0:
        for key in list(loops.keys()):
            loops[key] = loops[key] * master_gain
    loop_mix_peak = float(np.max(np.abs(loops["mix"])))

    loop_length = int(len(loops["mix"]))

    # 把布局中的淡化区位置回填到接合表。
    layout_by_joint = {b["joint_id"]: b for b in layout if b.get("kind") == "block"}
    for row in joint_rows:
        block = layout_by_joint[row["id"]]
        row["fade_start_sample"] = block["fade_start"]
        row["fade_end_sample"] = block["fade_end"]
        row["seam_sample"] = block["fade_start"]

    # 段落环形布局起点（含跨环回绕说明）。
    ring_offsets = [0] * len(sec_ids)
    for k in range(1, len(sec_ids)):
        prev_linear = linear_joint_ids[k - 1]
        ring_offsets[k] = ring_offsets[k - 1] + section_rows[k - 1]["remapped_length_samples"] - int(
            fade_tables[prev_linear]["F"]
        )
    for idx, row in enumerate(section_rows):
        row["ring_start_sample"] = int(ring_offsets[idx])
        row["ring_end_sample"] = int(ring_offsets[idx] + row["remapped_length_samples"])
        row["ring_wraps"] = bool(row["ring_end_sample"] > loop_length)

    # ---- 6. 残差检测与归因 ----
    # 在施加偏移后的修正片段头部上复测鼓/贝斯分拍残差（整数偏移后应≈舍入误差）。
    post_phase_residual: dict[str, float] = {}
    for row in joint_rows:
        to_sid = row["to_section"]
        jid = row["id"]
        drum_head = stretched["drums"][to_sid][:head_len]
        bass_head = stretched["bass"][to_sid][:head_len]
        drum_shifted = shift_fragment(drum_head, int(shifts["drums"][to_sid]))
        bass_shifted = shift_fragment(bass_head, int(shifts["bass"][to_sid]))
        remeasured = detect_joint_phase(drum_shifted, bass_shifted, beat_samples, sample_rate=sr)
        post_phase_residual[jid] = abs(float(remeasured["phase_diff_samples"]))

    joint_meta = {
        j["id"]: {"fade_ratio": float(j["fade_ratio"]), "from_section": j["from_section"], "to_section": j["to_section"]}
        for j in cfg["joints"]
    }
    residual_list, metric_rows = scan_residuals(
        loops, layout, joint_meta, cfg, beat_samples, phase_residual_by_joint=post_phase_residual
    )
    metrics_by_joint = {m["joint_id"]: m for m in metric_rows}
    for row in joint_rows:
        metrics = metrics_by_joint[row["id"]]
        post_res = float(metrics["phase_residual_samples"])
        row["phase"]["post_correction_residual_samples"] = post_res
        row["phase"]["post_correction_pass"] = bool(post_res <= float(tol["phase_align_samples"]))
        row["residual_metrics"] = {
            k: metrics[k]
            for k in (
                "adj_diff_rms",
                "adj_diff_p99",
                "level_jump_db",
                "level_section_delta_db",
                "clip_count",
                "flat_top_samples",
                "cause",
                "cause_label",
            )
        }

    # ---- 产物落盘 ----
    for tid in TRACK_IDS + ["mix"]:
        write_f32_raw(out_dir / "loops" / f"loop_{tid}.f32.pcm", loops[tid])
        write_wav_int16(out_dir / "loops" / f"loop_{tid}.wav", loops[tid], sr)

    tables_dir = out_dir / "tables"
    _write_json(tables_dir / "section_remap.json", {"sample_rate": sr, "beat_samples_target": beat_samples, "sections": section_rows})
    _write_json(tables_dir / "phase_correction.json", {"sample_rate": sr, "joints": joint_rows})
    _write_json(tables_dir / "gains.json", {"sections": [{"section_id": s["id"], **gains_by_sid[s["id"]]} for s in sections], "master_safety_gain": master_gain})
    _write_json(tables_dir / "joint_metrics.json", {"joints": metric_rows})
    _write_json(tables_dir / "residual_list.json", {"residuals": residual_list, "count": len(residual_list)})

    _write_csv(
        tables_dir / "section_remap.csv",
        [
            {
                "id": s["id"],
                "raw_start": s["raw_start_sample"],
                "raw_end": s["raw_end_sample"],
                "marked_beat_seconds": s["marked_beat_seconds"],
                "estimated_beat_seconds": round(s["estimated_beat_seconds"], 8),
                "injected_beat_seconds": round(s["injected_beat_seconds"], 8),
                "beat_error_rel": f"{s['beat_error_rel']:.3e}",
                "stretch_alpha": round(s["stretch_alpha"], 6),
                "remapped_length": s["remapped_length_samples"],
                "grid_start": s["remap_start_sample"],
                "grid_end": s["remap_end_sample"],
                "ring_start": s["ring_start_sample"],
                "ring_end": s["ring_end_sample"],
                "gain": round(s["gain"], 6),
            }
            for s in section_rows
        ],
    )
    _write_csv(
        tables_dir / "phase_correction.csv",
        [
            {
                "joint": j["id"],
                "from": j["from_section"],
                "to": j["to_section"],
                "fade_start": j["fade_start_sample"],
                "fade_end": j["fade_end_sample"],
                "drum_phase": round(j["phase"]["drum_phase_samples"], 3),
                "bass_phase": round(j["phase"]["bass_phase_samples"], 3),
                "phase_diff": round(j["phase"]["phase_diff_samples"], 3),
                "cc_lag": round(j["phase"]["cc_lag_samples"], 3),
                "common_offset": j["phase"]["common_fragment_offset_samples"],
                "bass_relative_offset": j["phase"]["bass_relative_offset_samples"],
                "post_residual": round(j["phase"]["post_correction_residual_samples"], 3),
                "pass": j["phase"]["post_correction_pass"],
            }
            for j in joint_rows
        ],
    )
    _write_csv(
        tables_dir / "gains.csv",
        [
            {
                "section": sid,
                "gain": round(info["gain"], 6),
                "gain_unconstrained": round(info["gain_unconstrained"], 6),
                "target_dbfs": info["target_level_dbfs"],
                "measured_dbfs": round(info["measured_level_dbfs"], 3),
                "loudness_dev_db": round(info["loudness_deviation_db"], 3),
                "peak_final": round(info["peak_final"], 5),
                "limiter_engaged": info["limiter_engaged"],
                "limiter_activation_count": info["limiter_activation_count"],
            }
            for sid, info in gains_by_sid.items()
        ],
    )

    snapshot: dict[str, Any] = {
        "config_signature": config_signature(cfg),
        "config_path": cfg.get("_config_path"),
        "note": record_note,
        "sample_rate": sr,
        "target_beat_samples": beat_samples,
        "loop_length_samples": loop_length,
        "loop_length_seconds": loop_length / sr,
        "master_safety_gain": master_gain,
        "loop_mix_peak": loop_mix_peak,
        "sections": section_rows,
        "sine_check": sine_info,
        "joints": joint_rows,
        "gains": [{"section_id": sid, **gains_by_sid[sid]} for sid in sec_ids],
        "residuals": residual_list,
        "cache_stats": cache.stats(),
        "outputs": {
            "output_dir": str(out_dir),
            "loops": {tid: f"loops/loop_{tid}.wav" for tid in TRACK_IDS + ["mix"]},
            "tables": "tables/",
            "fades": "fades/",
            "stretched": "stretched/",
        },
    }
    _write_json(tables_dir / "pipeline_snapshot.json", snapshot)

    if write_record:
        append_round(record_path, snapshot)

    return {
        "snapshot": snapshot,
        "loops": loops,
        "layout": layout,
        "section_rows": section_rows,
        "joint_rows": joint_rows,
        "residual_list": residual_list,
        "metric_rows": metric_rows,
        "sine_info": sine_info,
        "cache_stats": cache.stats(),
        "output_dir": str(out_dir),
    }


def _expected_scaled_diff(markers: dict, to_sid: str, section_rows: list[dict]) -> float | None:
    """注入的贝斯段内偏移经该段伸缩比例缩放后的期望相位差（采样）。"""
    injected = {s["id"]: s for s in markers.get("sections", [])}.get(to_sid)
    row = next((s for s in section_rows if s["id"] == to_sid), None)
    if not injected or row is None:
        return None
    raw_off = float(injected.get("injected_bass_offset_samples", 0))
    return raw_off * float(row["stretch_alpha"])


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
