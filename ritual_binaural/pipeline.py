"""渲染管线：单声源双耳渲染、全量渲染、事件装配与材质增量重算。"""

from __future__ import annotations
import math
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from . import __version__
from .acoustics import sabine_rt60, synthesize_tail_stereo
from .dsp import (
    energy,
    overlap_save_convolve,
    peak_normalize,
    pearson_correlation,
    segment_energy_distribution,
    pan_direct_stereo,
    ear_delay_indices_for_image,
    ild_gains,
)
from .geometry import bearing_angles, enumerate_reflections, window_order_cap
from .schema import Event, Room, SourceSpec, canonical_json, load_events, verify_all_track_rates
from .snapshot import build_snapshot, write_snapshot


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_track_mono(path: str | Path) -> np.ndarray:
    audio, sr = sf.read(str(path), dtype="float64", always_2d=False)
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    return np.asarray(audio, dtype=np.float64)


def _stereo_from_channels(left: np.ndarray, right: np.ndarray, length: int | None = None) -> np.ndarray:
    n = max(left.size, right.size, length or 0)
    l = np.zeros(n, dtype=np.float64)
    r = np.zeros(n, dtype=np.float64)
    l[: left.size] = left
    r[: right.size] = right
    return np.stack([l, r], axis=0)


def _shift_stereo(stereo: np.ndarray, samples: int) -> np.ndarray:
    if samples <= 0:
        return stereo
    return np.concatenate(
        [np.zeros((2, samples), dtype=np.float64), stereo], axis=1
    )


def render_source(
    room: Room,
    source: SourceSpec,
    track_audio: np.ndarray,
    rt_report=None,
) -> dict[str, Any]:
    """渲染单个声源：早期反射 + 尾音独立通道、双耳声像、干湿/预延迟、归一。"""
    sr = room.sample_rate
    cfg = room.render_config
    if rt_report is None:
        rt_report = sabine_rt60(room)

    reflections = enumerate_reflections(room, source)
    direct = next(r for r in reflections if r.order == 0)
    early_window_s = float(cfg["early_window_ms"]) / 1000.0
    n_early = int(round(early_window_s * sr))
    ear_pad = int(math.ceil(room.listener.head_radius_cm / 100.0 / room.c * sr)) + 2
    h_early_len = n_early + ear_pad

    # ---- 早期反射双耳脉冲响应：每条镜像按其入射方向做 ILD 与耳距 ITD ----
    h_early_l = np.zeros(h_early_len, dtype=np.float64)
    h_early_r = np.zeros(h_early_len, dtype=np.float64)
    tap_records = []
    for refl in reflections:
        if refl.order == 0:
            continue
        k_l, k_r = ear_delay_indices_for_image(refl.image_cm, room, refl.direct_length_cm)
        _, _, ild_db = ild_gains(refl.az_deg, float(cfg["ild_max_db"]))
        g_l, g_r, _ = ild_gains(refl.az_deg, float(cfg["ild_max_db"]))
        amp = refl.amplitude_gain
        if k_l < h_early_len:
            h_early_l[k_l] += amp * g_l
        if k_r < h_early_len:
            h_early_r[k_r] += amp * g_r
        tap_records.append(
            {
                "order": refl.order,
                "tap_sample_center": refl.tap_sample,
                "ear_tap_samples": [k_l, k_r],
                "azimuth_deg": refl.az_deg,
                "elevation_deg": refl.el_deg,
                "amplitude_gain": refl.amplitude_gain,
                "ild_db": round(ild_db, 4),
                "surfaces": list(refl.sequence_surfaces),
            }
        )

    block_new = int(cfg["conv_block_new"])
    early_l = overlap_save_convolve(track_audio, h_early_l, block_new=block_new)
    early_r = overlap_save_convolve(track_audio, h_early_r, block_new=block_new)
    early_stereo_raw = _stereo_from_channels(early_l, early_r)

    # ---- 尾音：Sabine 频段 RT 驱动的固定种子指数衰减随机尾音，起点对齐窗截断 ----
    h_tail_l, h_tail_r, tail_meta = synthesize_tail_stereo(
        room, source.source_id, rt_report, early_offset_samples=n_early
    )
    tail_l = overlap_save_convolve(track_audio, h_tail_l, block_new=block_new)
    tail_r = overlap_save_convolve(track_audio, h_tail_r, block_new=block_new)
    tail_stereo_raw = _stereo_from_channels(tail_l, tail_r)

    # ---- 直达干声按直达方位做双耳 ILD/ITD ----
    dry_l, dry_r, pan_info = pan_direct_stereo(track_audio, direct.az_deg, room)
    dry_stereo_raw = _stereo_from_channels(dry_l, dry_r)

    # ---- 声源级干湿比、通道增益与预延迟 ----
    dry_wet = float(source.dry_wet if source.dry_wet is not None else cfg["dry_wet"])
    g_dry = math.cos(dry_wet * np.pi / 2.0)
    g_wet = math.sin(dry_wet * np.pi / 2.0)
    g_early = float(source.early_gain if source.early_gain is not None else cfg["early_gain"])
    g_tail = float(source.tail_gain if source.tail_gain is not None else cfg["tail_gain"])
    pre_delay_ms = float(source.pre_delay_ms if source.pre_delay_ms is not None else cfg["pre_delay_ms"])
    pre_delay_samples = int(round(pre_delay_ms / 1000.0 * sr))
    source_gain = float(source.gain)

    base_len = max(dry_stereo_raw.shape[1], early_stereo_raw.shape[1], tail_stereo_raw.shape[1])
    dry_bus = _fit_length(dry_stereo_raw, base_len) * (g_dry * source_gain)
    early_bus = _fit_length(early_stereo_raw, base_len) * (g_wet * g_early * source_gain)
    tail_bus = _fit_length(tail_stereo_raw, base_len) * (g_wet * g_tail * source_gain)
    # 预延迟只作用于湿声（早期+尾音一起平移，保持二者无缝衔接）。
    early_bus = _shift_stereo(early_bus, pre_delay_samples)
    tail_bus = _shift_stereo(tail_bus, pre_delay_samples)
    total_len = base_len + pre_delay_samples
    dry_bus = _fit_length(dry_bus, total_len)
    early_bus = _fit_length(early_bus, total_len)
    tail_bus = _fit_length(tail_bus, total_len)

    mixed = dry_bus + early_bus + tail_bus
    mixed_norm, norm_gain = peak_normalize(mixed, ceiling=float(cfg["master_ceiling"]))
    dry_bus *= norm_gain
    early_bus *= norm_gain
    tail_bus *= norm_gain
    final_stereo = dry_bus + early_bus + tail_bus

    e_dry = energy(dry_bus)
    e_early = energy(early_bus)
    e_tail = energy(tail_bus)
    budget = e_dry + e_early + e_tail
    shares = {
        "direct": e_dry / budget if budget > 0 else 0.0,
        "early": e_early / budget if budget > 0 else 0.0,
        "tail": e_tail / budget if budget > 0 else 0.0,
    }
    corr = pearson_correlation(final_stereo[0], final_stereo[1])

    az_layout, el_layout, _ = bearing_angles(
        np.asarray(source.position_cm, dtype=np.float64),
        np.asarray(room.listener.position_cm, dtype=np.float64),
        room.listener.facing_deg,
    )
    order_counts: dict[str, int] = {}
    for refl in reflections:
        order_counts[str(refl.order)] = order_counts.get(str(refl.order), 0) + 1

    source_fp_payload = {
        "room_fingerprint": room.fingerprint(),
        "source_id": source.source_id,
        "position_cm": list(source.position_cm),
        "track": source.track,
        "track_sha256": sha256_bytes(track_audio.astype(np.float64).tobytes()),
        "source_mix": {
            "gain": source.gain, "dry_wet": dry_wet, "pre_delay_ms": pre_delay_ms,
            "early_gain": g_early, "tail_gain": g_tail,
        },
        "render_config": cfg,
        "seed": room.seed,
    }
    report = {
        "source_id": source.source_id,
        "name": source.name,
        "track": source.track,
        "position_cm": list(source.position_cm),
        "layout_azimuth_deg": round(az_layout, 4),
        "layout_elevation_deg": round(el_layout, 4),
        "azimuth_deg": round(direct.az_deg, 4),
        "elevation_deg": round(direct.el_deg, 4),
        "binaural": pan_info,
        "reflection_count_total": len(reflections) - 1,
        "reflection_order_counts": order_counts,
        "reflections": [r.to_dict() for r in reflections],
        "early_taps_binaural": tap_records,
        "tail_meta": tail_meta,
        "mix": {
            "dry_wet": dry_wet, "g_dry": round(g_dry, 6), "g_wet": round(g_wet, 6),
            "early_gain": g_early, "tail_gain": g_tail,
            "pre_delay_ms": pre_delay_ms, "pre_delay_samples": pre_delay_samples,
            "per_source_norm_gain": round(norm_gain, 8),
        },
        "energy": {
            "direct": e_dry, "early": e_early, "tail": e_tail,
            "final_stereo": energy(final_stereo),
        },
        "energy_shares": {k: round(v, 6) for k, v in shares.items()},
        "stereo_correlation": round(corr, 6),
        "source_input_fingerprint": "srcfp_" + hashlib.sha256(
            canonical_json(source_fp_payload).encode("utf-8")
        ).hexdigest()[:16],
    }
    return {
        "report": report,
        "final_stereo": final_stereo,
        "components": {"dry": dry_bus, "early": early_bus, "tail": tail_bus},
    }


def _fit_length(stereo: np.ndarray, length: int) -> np.ndarray:
    if stereo.shape[1] == length:
        return stereo
    if stereo.shape[1] > length:
        return stereo[:, :length]
    return np.concatenate(
        [stereo, np.zeros((2, length - stereo.shape[1]), dtype=np.float64)], axis=1
    )


def transform_event_stereo(stereo: np.ndarray, event: Event, sr: int, fade_ms: float = 10.0) -> np.ndarray:
    """按事件的 offset/duration 截取片段并加短淡变，再乘事件增益。"""
    out = stereo
    offset = int(round(event.offset_s * sr))
    if offset > 0 or event.duration_s is not None:
        start = min(offset, out.shape[1])
        if event.duration_s is None:
            end = out.shape[1]
        else:
            end = min(out.shape[1], start + int(round(event.duration_s * sr)))
        out = out[:, start:end].copy()
        fade = min(int(round(fade_ms / 1000.0 * sr)), max(1, out.shape[1] // 2))
        if fade > 1:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float64)
            out[:, :fade] *= ramp
            out[:, -fade:] *= ramp[::-1]
    if abs(event.gain - 1.0) > 1e-12:
        out = out * event.gain
    return out


def place_event(mix: np.ndarray, stereo: np.ndarray, event: Event, sr: int) -> None:
    seg = transform_event_stereo(stereo, event, sr)
    start = int(round(event.start_s * sr))
    end = start + seg.shape[1]
    if end > mix.shape[1]:
        raise ValueError(f"装配缓冲不足: 需要 {end} 样本，仅有 {mix.shape[1]}")
    mix[:, start:end] += seg


def estimate_mix_length(events: list[Event], source_lengths: dict[str, int], sr: int) -> int:
    max_end = 0
    for ev in events:
        src_len = source_lengths.get(ev.source_id, 0)
        seg_len = src_len
        if ev.duration_s is not None:
            seg_len = min(src_len, int(round((ev.offset_s + ev.duration_s) * sr)))
        elif ev.offset_s > 0:
            seg_len = max(0, src_len - int(round(ev.offset_s * sr)))
        end = int(round(ev.start_s * sr)) + seg_len
        max_end = max(max_end, end)
    return max_end + int(0.5 * sr)


def write_stereo_wav(path: Path, stereo: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.ascontiguousarray(stereo.T).astype(np.float32), sr, subtype="FLOAT")


def aggregate_global_metrics(
    room: Room,
    events: list[Event],
    source_reports: list[dict[str, Any]],
    mix: np.ndarray,
    component_buffers: dict[str, np.ndarray] | None = None,
) -> dict[str, Any]:
    sr = room.sample_rate
    mix_for_metrics = mix
    correlation = pearson_correlation(mix_for_metrics[0], mix_for_metrics[1])
    segments = segment_energy_distribution(
        mix_for_metrics, sr, segment_count=int(room.render_config["segment_count"])
    )

    # 按事件放置权重聚合各声源分量能量（归因口径）。
    weight_by_source: dict[str, float] = {}
    for ev in events:
        weight_by_source[ev.source_id] = weight_by_source.get(ev.source_id, 0.0) + ev.gain ** 2
    agg = {"direct": 0.0, "early": 0.0, "tail": 0.0}
    for rep in source_reports:
        w = weight_by_source.get(rep["source_id"], 1.0)
        for key in agg:
            agg[key] += float(rep["energy"][key]) * w
    budget = sum(agg.values())
    attributed = {k: (v / budget if budget > 0 else 0.0) for k, v in agg.items()}

    mix_energy = energy(mix_for_metrics)
    bus_shares: dict[str, float] | None = None
    if component_buffers is not None:
        bus_energy = {k: energy(buf) for k, buf in component_buffers.items()}
        bus_shares = {k: (v / mix_energy if mix_energy > 0 else 0.0) for k, v in bus_energy.items()}

    return {
        "sample_rate": sr,
        "channels": 2,
        "duration_s": round(mix_for_metrics.shape[1] / sr, 4),
        "peak": float(np.max(np.abs(mix_for_metrics))) if mix_for_metrics.size else 0.0,
        "rms": float(np.sqrt(np.mean(mix_for_metrics ** 2))) if mix_for_metrics.size else 0.0,
        "binaural_channel_correlation": round(correlation, 6),
        "energy": {
            "mix_total": mix_energy,
            "attributed_component_energy": {k: v for k, v in agg.items()},
            "attributed_shares": {k: round(v, 6) for k, v in attributed.items()},
            "bus_share_of_final_mix": (
                {k: round(v, 6) for k, v in bus_shares.items()} if bus_shares else None
            ),
        },
        "segment_energy": segments,
    }


def run_full_render(
    room: Room,
    events: list[Event],
    tracks_dir: str | Path,
    out_dir: str | Path,
    *,
    snapshot_seq: int = 1,
    write_markdown: bool = True,
) -> dict[str, Any]:
    out = Path(out_dir)
    sources_dir = out / "sources"
    snap_dir = out / "snapshots"
    sources_dir.mkdir(parents=True, exist_ok=True)
    snap_dir.mkdir(parents=True, exist_ok=True)
    tracks_root = Path(tracks_dir)
    verify_all_track_rates(room, tracks_root)

    rt_report = sabine_rt60(room)
    window_info = window_order_cap(room, float(room.render_config["early_window_ms"]) / 1000.0)

    results: dict[str, dict[str, Any]] = {}
    source_reports: list[dict[str, Any]] = []
    source_lengths: dict[str, int] = {}
    for source in room.sources:
        track_path = tracks_root / source.track
        audio = load_track_mono(track_path)
        rendered = render_source(room, source, audio, rt_report=rt_report)
        rep = rendered["report"]
        wav_path = sources_dir / f"{source.source_id}.wav"
        write_stereo_wav(wav_path, rendered["final_stereo"], room.sample_rate)
        rep["stereo_wav"] = str(wav_path.relative_to(out))
        rep["stereo_wav_sha256"] = sha256_file(wav_path)
        metrics_path = sources_dir / f"{source.source_id}.json"
        metrics_path.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rep["metrics_json"] = str(metrics_path.relative_to(out))
        results[source.source_id] = rendered
        source_reports.append(rep)
        source_lengths[source.source_id] = rendered["final_stereo"].shape[1]

    mix_len = estimate_mix_length(events, source_lengths, room.sample_rate)
    mix = np.zeros((2, mix_len), dtype=np.float64)
    comp_buffers = {
        "direct": np.zeros((2, mix_len), dtype=np.float64),
        "early": np.zeros((2, mix_len), dtype=np.float64),
        "tail": np.zeros((2, mix_len), dtype=np.float64),
    }
    for ev in events:
        rendered = results[ev.source_id]
        place_event(mix, rendered["final_stereo"], ev, room.sample_rate)
        component_map = (("dry", "direct"), ("early", "early"), ("tail", "tail"))
        for comp_key, buffer_key in component_map:
            place_event(comp_buffers[buffer_key], rendered["components"][comp_key], ev, room.sample_rate)

    mix, master_gain = peak_normalize(mix, ceiling=float(room.render_config["master_ceiling"]))
    for key in comp_buffers:
        comp_buffers[key] *= master_gain

    mix_wav = out / "binaural_render.wav"
    write_stereo_wav(mix_wav, mix, room.sample_rate)

    global_metrics = aggregate_global_metrics(
        room, events, source_reports, mix, component_buffers=comp_buffers
    )
    global_metrics["master_norm_gain"] = round(master_gain, 8)

    report = {
        "tool": "ritual-binaural",
        "tool_version": __version__,
        "schema": "ritual-render-report/v1",
        "mode": "full",
        "room": {
            "name": room.name,
            "path": str(room.path) if room.path else None,
            "fingerprint": room.fingerprint(),
            "material_version": room.material_version_hash(),
            "seed": room.seed,
            "sample_rate": room.sample_rate,
            "dims_cm": list(room.dims_cm),
            "listener": {
                "position_cm": list(room.listener.position_cm),
                "facing_deg": room.listener.facing_deg,
                "head_radius_cm": room.listener.head_radius_cm,
            },
        },
        "acoustics": rt_report.to_dict(),
        "early_window": window_info,
        "render_config": room.render_config,
        "events": [
            {
                "event_id": e.event_id, "source_id": e.source_id, "track": e.track,
                "start_s": e.start_s, "gain": e.gain, "label": e.label,
                "offset_s": e.offset_s, "duration_s": e.duration_s,
            }
            for e in events
        ],
        "sources": source_reports,
        "global_metrics": global_metrics,
        "outputs": {
            "binaural_wav": str(mix_wav.relative_to(out)),
            "sources_dir": "sources",
            "snapshots_dir": "snapshots",
            "diagnostics_json": "diagnostics.json",
            "diagnostics_md": "diagnostics.md",
        },
    }
    diag_path = out / "diagnostics.json"
    diag_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    outputs = {
        "binaural_wav": str(mix_wav),
        "diagnostics_json": str(diag_path),
        "diagnostics_md": str(out / "diagnostics.md"),
        "sources_dir": str(sources_dir),
        "snapshots_dir": str(snap_dir),
    }
    snapshot = build_snapshot(
        seq=snapshot_seq, room=room, report=report, outputs=outputs,
        incremental={"mode": "full"},
    )
    snap_path = snap_dir / f"snapshot_v{snapshot_seq}.json"
    write_snapshot(snap_path, snapshot)
    report["outputs"]["snapshot"] = str(snap_path.relative_to(out))
    diag_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if write_markdown:
        from .report import write_diagnostics_markdown

        write_diagnostics_markdown(report, out / "diagnostics.md")

    return report


def find_latest_snapshot(out_dir: str | Path) -> Path:
    snap_dir = Path(out_dir) / "snapshots"
    snaps = sorted(snap_dir.glob("snapshot_v*.json"), key=lambda p: p.stat().st_mtime)
    if not snaps:
        raise FileNotFoundError(f"在 {snap_dir} 下找不到快照")
    return snaps[-1]


def run_incremental_update(
    edited_room: Room,
    edit_info: dict[str, Any],
    events: list[Event],
    tracks_dir: str | Path,
    prev_out_dir: str | Path,
    out_dir: str | Path,
    *,
    snapshot_seq: int | None = None,
) -> dict[str, Any]:
    """单面材质修改后的增量重算。

    判定依据：对每个声源枚举早期窗内镜像路径，若某条反射序列包含被修改的面
    （或被改材质所附着的面），则该声源受影响，用新房间参数完整重算；其余
    声源直接复用上一次运行的逐样本产物（WAV + 指标 JSON），并校验哈希。
    """
    prev_out = Path(prev_out_dir)
    out = Path(out_dir)
    sources_dir = out / "sources"
    snap_dir = out / "snapshots"
    sources_dir.mkdir(parents=True, exist_ok=True)
    snap_dir.mkdir(parents=True, exist_ok=True)
    tracks_root = Path(tracks_dir)
    verify_all_track_rates(edited_room, tracks_root)

    prev_snapshot_path = find_latest_snapshot(prev_out)
    prev_snapshot = json.loads(prev_snapshot_path.read_text(encoding="utf-8"))
    prev_seq = int(prev_snapshot.get("snapshot_seq", 1))
    seq = snapshot_seq or prev_seq + 1

    changed_surfaces = set(edit_info.get("changed_surfaces", []))
    for mid in edit_info.get("changed_materials", []):
        for key, surface in edited_room.surfaces.items():
            if surface.material_id == mid:
                changed_surfaces.add(key)

    rt_report = sabine_rt60(edited_room)
    window_info = window_order_cap(
        edited_room, float(edited_room.render_config["early_window_ms"]) / 1000.0
    )

    source_decisions: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    source_reports: list[dict[str, Any]] = []
    source_lengths: dict[str, int] = {}

    prev_source_by_id = {s["source_id"]: s for s in prev_snapshot["sources"]}

    for source in edited_room.sources:
        reflections = enumerate_reflections(edited_room, source)
        hits: list[dict[str, Any]] = []
        affected = False
        for refl in reflections:
            overlap = [sf_key for sf_key in refl.sequence_surfaces if sf_key in changed_surfaces]
            if overlap:
                affected = True
                hits.append(
                    {
                        "order": refl.order,
                        "delay_ms": round(refl.delay_s * 1000.0, 3),
                        "involved_changed_surfaces": overlap,
                        "sequence": list(refl.sequence_surfaces),
                    }
                )
        prev_meta = prev_source_by_id.get(source.source_id, {})
        prev_wav_rel = prev_meta.get("source_artifact") or f"sources/{source.source_id}.wav"
        prev_wav = prev_out / prev_wav_rel
        new_wav = sources_dir / f"{source.source_id}.wav"
        new_metrics = sources_dir / f"{source.source_id}.json"

        if affected:
            audio = load_track_mono(tracks_root / source.track)
            rendered = render_source(edited_room, source, audio, rt_report=rt_report)
            rep = rendered["report"]
            write_stereo_wav(new_wav, rendered["final_stereo"], edited_room.sample_rate)
            rep["stereo_wav"] = str(new_wav.relative_to(out))
            rep["stereo_wav_sha256"] = sha256_file(new_wav)
            new_metrics.write_text(
                json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            rep["metrics_json"] = str(new_metrics.relative_to(out))
            results[source.source_id] = rendered
            source_reports.append(rep)
            source_lengths[source.source_id] = rendered["final_stereo"].shape[1]
            decision = {
                "source_id": source.source_id,
                "name": source.name,
                "status": "recomputed",
                "basis": (
                    f"早期窗内有 {len(hits)} 条镜像路径经过被修改面 {sorted(changed_surfaces)}；"
                    "反射幅度链与 Sabine 尾音均按新材质重算"
                ),
                "changed_surface_hits": hits,
                "previous_sha256": prev_meta.get("stereo_wav_sha256"),
                "new_sha256": rep["stereo_wav_sha256"],
                "samples_changed": prev_meta.get("stereo_wav_sha256") != rep["stereo_wav_sha256"],
            }
        else:
            if not prev_wav.is_file():
                raise FileNotFoundError(
                    f"未受影响声源 {source.source_id} 缺少可复用产物 {prev_wav}，无法增量复用"
                )
            shutil.copyfile(prev_wav, new_wav)
            prev_metrics_rel = prev_meta.get("source_metrics") or f"sources/{source.source_id}.json"
            prev_metrics = prev_out / prev_metrics_rel
            if prev_metrics.is_file():
                shutil.copyfile(prev_metrics, new_metrics)
            reused_sha = sha256_file(new_wav)
            if prev_meta.get("stereo_wav_sha256") and reused_sha != prev_meta["stereo_wav_sha256"]:
                raise RuntimeError(
                    f"复用声源 {source.source_id} 的哈希与快照记录不一致，拒绝使用过期缓存"
                )
            cached_report = json.loads(new_metrics.read_text(encoding="utf-8")) if new_metrics.is_file() else None
            if cached_report is None:
                raise FileNotFoundError(f"复用声源 {source.source_id} 缺少指标 JSON")
            cached_report["stereo_wav"] = str(new_wav.relative_to(out))
            cached_report["stereo_wav_sha256"] = reused_sha
            cached_report["metrics_json"] = str(new_metrics.relative_to(out))
            new_metrics.write_text(
                json.dumps(cached_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            source_reports.append(cached_report)
            wav_audio, _ = sf.read(str(new_wav), dtype="float64", always_2d=True)
            source_lengths[source.source_id] = wav_audio.shape[0]
            decision = {
                "source_id": source.source_id,
                "name": source.name,
                "status": "reused",
                "basis": (
                    f"早期窗内全部镜像路径均不经过被修改面 {sorted(changed_surfaces)}；"
                    "该声源双耳产物沿用上一运行逐样本结果（WAV 哈希校验一致）"
                ),
                "changed_surface_hits": [],
                "previous_sha256": prev_meta.get("stereo_wav_sha256"),
                "new_sha256": reused_sha,
                "samples_unchanged": True,
            }
        source_decisions.append(decision)

    mix_len = estimate_mix_length(events, source_lengths, edited_room.sample_rate)
    mix = np.zeros((2, mix_len), dtype=np.float64)
    for ev in events:
        if ev.source_id in results:
            stereo = results[ev.source_id]["final_stereo"]
        else:
            wav_audio, _ = sf.read(str(sources_dir / f"{ev.source_id}.wav"), dtype="float64",
                                    always_2d=True)
            stereo = np.ascontiguousarray(wav_audio.T)
        place_event(mix, stereo, ev, edited_room.sample_rate)

    mix, master_gain = peak_normalize(mix, ceiling=float(edited_room.render_config["master_ceiling"]))
    mix_wav = out / "binaural_render.wav"
    write_stereo_wav(mix_wav, mix, edited_room.sample_rate)

    global_metrics = aggregate_global_metrics(edited_room, events, source_reports, mix)
    global_metrics["master_norm_gain"] = round(master_gain, 8)

    affected_ids = [d["source_id"] for d in source_decisions if d["status"] == "recomputed"]
    reused_ids = [d["source_id"] for d in source_decisions if d["status"] == "reused"]
    incremental_block = {
        "mode": "path_dependency_incremental",
        "based_on_snapshot": str(prev_snapshot_path),
        "based_on_seq": prev_seq,
        "edit": edit_info,
        "changed_surfaces": sorted(changed_surfaces),
        "affected_sources": affected_ids,
        "unaffected_sources": reused_ids,
        "decisions": source_decisions,
        "note": (
            "受影响判定基于早期窗内镜像路径是否经过被修改面；尾音 RT 为全厅 Sabine 量，"
            "增量策略按题面业务规则只重算路径受影响声源，其余声源逐样本复用。"
        ),
    }

    report = {
        "tool": "ritual-binaural",
        "tool_version": __version__,
        "schema": "ritual-render-report/v1",
        "mode": "incremental",
        "room": {
            "name": edited_room.name,
            "path": str(edited_room.path) if edited_room.path else None,
            "fingerprint": edited_room.fingerprint(),
            "material_version": edited_room.material_version_hash(),
            "seed": edited_room.seed,
            "sample_rate": edited_room.sample_rate,
            "dims_cm": list(edited_room.dims_cm),
            "listener": {
                "position_cm": list(edited_room.listener.position_cm),
                "facing_deg": edited_room.listener.facing_deg,
                "head_radius_cm": edited_room.listener.head_radius_cm,
            },
        },
        "acoustics": rt_report.to_dict(),
        "early_window": window_info,
        "render_config": edited_room.render_config,
        "events": [
            {"event_id": e.event_id, "source_id": e.source_id, "track": e.track,
             "start_s": e.start_s, "gain": e.gain, "label": e.label}
            for e in events
        ],
        "sources": source_reports,
        "global_metrics": global_metrics,
        "incremental": incremental_block,
        "outputs": {
            "binaural_wav": str(mix_wav.relative_to(out)),
            "sources_dir": "sources",
            "snapshots_dir": "snapshots",
            "diagnostics_json": "diagnostics.json",
            "diagnostics_md": "diagnostics.md",
            "incremental_report_json": "incremental_report.json",
        },
    }
    (out / "diagnostics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "incremental_report.json").write_text(
        json.dumps(incremental_block, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    outputs = {
        "binaural_wav": str(mix_wav),
        "diagnostics_json": str(out / "diagnostics.json"),
        "diagnostics_md": str(out / "diagnostics.md"),
        "incremental_report_json": str(out / "incremental_report.json"),
        "sources_dir": str(sources_dir),
        "snapshots_dir": str(snap_dir),
    }
    snapshot = build_snapshot(
        seq=seq, room=edited_room, report=report, outputs=outputs,
        based_on=str(prev_snapshot_path), incremental=incremental_block,
    )
    snap_path = snap_dir / f"snapshot_v{seq}.json"
    write_snapshot(snap_path, snapshot)
    report["outputs"]["snapshot"] = str(snap_path.relative_to(out))
    (out / "diagnostics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    from .report import write_diagnostics_markdown

    write_diagnostics_markdown(report, out / "diagnostics.md")
    return report
