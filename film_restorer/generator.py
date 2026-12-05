"""Deterministic synthetic scanner/audio sample generator."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .config import load_config, samples_per_frame
from .io_utils import (
    all_file_hashes,
    ensure_dir,
    file_hashes,
    read_json,
    sha256_file,
    write_json,
    write_npy,
    write_wav,
)
from .mapping import build_frame_map, derive_truth_views


def _shot_brightness(
    shot: dict[str, Any],
    shot_index: int,
    seed: int,
    start_frame: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    count = int(shot["frames"])
    n = np.arange(count, dtype=np.float64)
    rng = np.random.default_rng(np.random.SeedSequence([int(seed), 0xB4, shot_index]))

    period = float(shot["flicker_period_frames"])
    amplitude = float(shot["flicker_amplitude"])
    phase = float(shot["flicker_phase_rad"])
    baseline = (
        float(shot["base_level"])
        + float(shot["trend_per_frame"]) * n
        + float(shot["slow_modulation_amplitude"])
        * np.sin(2.0 * np.pi * (n + start_frame) / max(float(count), 1.0) + 0.4 * shot_index)
    )
    flicker = amplitude * np.sin(2.0 * np.pi * n / period + phase)
    noise_sigma = float(shot["noise_sigma"])
    noise = rng.normal(0.0, noise_sigma, count) if noise_sigma > 0.0 else np.zeros(count)

    probability = float(shot["damage_probability"])
    if probability > 0.0:
        damage = rng.random(count) < probability
        # Sparse scan/dust damage creates large photometric outliers. The
        # flags themselves are the authoritative annotation.
        signs = rng.choice(np.array([-1.0, 1.0]), size=count)
        spikes = rng.normal(32.0, 9.0, count)
        noise = noise + damage.astype(np.float64) * signs * spikes
    else:
        damage = np.zeros(count, dtype=bool)

    brightness = baseline + flicker + noise
    parity = ((start_frame + np.arange(count)) % 2).astype(np.int8)
    return brightness.astype("<f8"), damage.astype(np.bool_), parity


def _pop_waveform(sample_rate: int, width: int, amplitude: float) -> tuple[np.ndarray, int]:
    radius = max(8, int(width) * 2)
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    envelope = np.exp(-(offsets / float(width)) ** 2)
    carrier = 0.82 * np.cos(2.0 * np.pi * 1650.0 * offsets / float(sample_rate))
    carrier += 0.18 * np.cos(2.0 * np.pi * 3300.0 * offsets / float(sample_rate))
    waveform = float(amplitude) * envelope * carrier
    return waveform.astype(np.float64), -radius


def _donor_anchor_truth(
    config: dict[str, Any],
    gaps: list[dict[str, Any]],
    pops: list[dict[str, Any]],
    gap: dict[str, Any],
) -> int | None:
    """Predict the deterministic donor anchor used by the repair stage.

    A donor must come from a clean occurrence of the same programme segment.
    Among valid repeats it chooses the nearest detected pop anchor, then the
    earliest sample as a stable tie-breaker.
    """

    audio_cfg = config["audio"]
    processing = config["processing"]
    block_length = int(audio_cfg["program_length_samples"])
    repeats = int(audio_cfg["program_repeats"])
    context = int(processing["fill_context_samples"])
    radius = int(processing["anchor_search_radius_samples"])
    start = int(gap["start_sample"])
    end = int(gap["end_sample"])
    local_start = start % block_length
    local_end = end % block_length
    if local_end <= local_start:
        return None

    candidates: list[tuple[int, int]] = []
    for block in range(repeats):
        donor_start = block * block_length + local_start
        donor_end = block * block_length + local_end
        context_start = donor_start - context
        context_end = donor_end + context
        if context_start < 0 or context_end > block * block_length + block_length:
            continue
        blocked = False
        for other in gaps:
            other_start = int(other["start_sample"])
            other_end = int(other["end_sample"])
            if other_start < context_end and other_end > context_start:
                blocked = True
                break
        if blocked:
            continue
        for pop in pops:
            distance = abs(int(pop["sample"]) - donor_start)
            if distance <= radius:
                candidates.append((distance, int(pop["sample"])))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return int(candidates[0][1])


def generate_sample(
    config_path: Path | str,
    data_dir: Path | str,
    *,
    clean: bool = True,
) -> dict[str, Any]:
    """Generate the complete deterministic sample and embedded truth."""

    config = load_config(config_path)
    data_dir = ensure_dir(data_dir)
    if clean:
        for child in data_dir.iterdir():
            if child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)

    seed = int(config["seed"])
    sample_rate = int(config["sample_rate"])
    fps = float(config["fps"])
    spf = samples_per_frame(config)

    brightness_parts: list[np.ndarray] = []
    damage_parts: list[np.ndarray] = []
    parity_parts: list[np.ndarray] = []
    shot_truth: list[dict[str, Any]] = []
    start_frame = 0
    for index, shot in enumerate(config["shots"]):
        values, damage, parity = _shot_brightness(shot, index, seed, start_frame)
        count = int(shot["frames"])
        brightness_parts.append(values)
        damage_parts.append(damage)
        parity_parts.append(parity)
        shot_truth.append(
            {
                "shot_id": str(shot["shot_id"]),
                "shot_index": index,
                "start_frame": int(start_frame),
                "end_frame": int(start_frame + count - 1),
                "frame_count": count,
                "period_frames": float(shot["flicker_period_frames"]),
                "amplitude": float(shot["flicker_amplitude"]),
                "phase_rad": float(shot["flicker_phase_rad"]),
                "pure_sine": bool(shot["pure_sine"]),
                "damage_frame_count": int(np.sum(damage)),
                "damage_ratio": float(np.mean(damage)),
            }
        )
        start_frame += count

    brightness = np.concatenate(brightness_parts).astype("<f8")
    damage_flags = np.concatenate(damage_parts).astype(np.bool_)
    field_parity = np.concatenate(parity_parts).astype(np.int8)
    frame_count = int(brightness.size)

    audio_cfg = config["audio"]
    block_length = int(audio_cfg["program_length_samples"])
    repeats = int(audio_cfg["program_repeats"])
    total_samples = block_length * repeats
    expected_samples = int(round(frame_count * spf))
    if total_samples != expected_samples:
        raise ValueError(
            f"audio length ({total_samples}) must match picture duration ({expected_samples})"
        )

    rng = np.random.default_rng(np.random.SeedSequence([seed, 0xA0]))
    time = np.arange(block_length, dtype=np.float64) / float(sample_rate)
    programme = np.zeros(block_length, dtype=np.float64)
    for tone in audio_cfg["base_tones"]:
        programme += float(tone["amplitude"]) * np.sin(
            2.0 * np.pi * float(tone["frequency_hz"]) * time
            + float(tone["phase_rad"])
        )
    programme += rng.normal(0.0, float(audio_cfg["noise_sigma"]), block_length)

    pop_wave, waveform_start_offset = _pop_waveform(
        sample_rate,
        int(audio_cfg["pop_width_samples"]),
        float(audio_cfg["pop_peak_amplitude"]),
    )
    pop_center_local = int(audio_cfg["pop_local_sample"])
    pop_blocks = [int(value) for value in audio_cfg["pop_blocks"]]
    template_begin = pop_center_local + waveform_start_offset
    template_end = template_begin + pop_wave.size
    if template_begin < 0 or template_end > block_length:
        raise ValueError("pop waveform falls outside the programme block")
    programme[template_begin:template_end] += pop_wave
    pops: list[dict[str, Any]] = []
    for sequence, block in enumerate(pop_blocks):
        centre = block * block_length + pop_center_local
        begin = centre + waveform_start_offset
        pops.append(
            {
                "pop_id": f"P{sequence + 1:02d}",
                "sample": int(begin + np.argmax(np.abs(pop_wave))),
                "frame": int((begin + np.argmax(np.abs(pop_wave))) // int(spf)),
                "peak_amplitude": float(np.max(np.abs(pop_wave))),
                "width_samples": int(np.count_nonzero(np.abs(pop_wave) >= float(audio_cfg["pop_peak_amplitude"]) * 0.10)),
                "block": int(block),
            }
        )

    audio = np.tile(programme, repeats)
    gaps_config = list(audio_cfg["gaps"])
    gaps: list[dict[str, Any]] = []
    for gap in gaps_config:
        start = int(gap["start_sample"])
        end = int(gap["end_sample"])
        if start < 0 or end > total_samples or start >= end:
            raise ValueError(f"invalid gap interval for {gap['gap_id']}")
        audio[start:end] = 0.0
        record = {
            "gap_id": str(gap["gap_id"]),
            "start_sample": start,
            "end_sample": end,
            "length_samples": int(end - start),
            "injected_fillable": bool(gap["injected_fillable"]),
            "note": str(gap.get("note", "")),
        }
        gaps.append(record)

    for gap in gaps:
        if gap["injected_fillable"]:
            gap["expected_anchor_sample"] = _donor_anchor_truth(config, gaps, pops, gap)
        else:
            gap["expected_anchor_sample"] = None

    pcm = np.clip(np.rint(audio * 32767.0), -32768, 32767).astype("<i2")

    frame_map = build_frame_map(frame_count, sample_rate, fps, gaps, pops)
    gap_frames, pop_frames = derive_truth_views(frame_map, gaps)

    truth = {
        "schema_version": "1.0",
        "seed": seed,
        "fps": fps,
        "sample_rate": sample_rate,
        "frame_count": frame_count,
        "samples_per_frame": float(spf),
        "pcm_sample_count": int(pcm.size),
        "shots": shot_truth,
        "gaps": gaps,
        "pops": pops,
        "gap_frame_spans": gap_frames,
        "pop_frames": pop_frames,
        "frame_map": frame_map,
        "audio_clock": {
            "sample_rate": sample_rate,
            "fps": fps,
            "samples_per_frame": float(spf),
            "samples_per_frame_integer": bool(abs(spf - round(spf)) < 1e-12),
            "audio_sample_count": int(pcm.size),
            "picture_sample_span": int(frame_map[-1]["end_sample"]),
        },
    }

    brightness_path = data_dir / "frames" / "brightness.npy"
    damage_path = data_dir / "frames" / "damage_flags.npy"
    parity_path = data_dir / "frames" / "field_parity.npy"
    pcm_path = data_dir / "audio" / "soundtrack.wav"
    truth_path = data_dir / "truth" / "truth.json"
    manifest_path = data_dir / "manifest.json"

    write_npy(brightness_path, brightness)
    write_npy(damage_path, damage_flags)
    write_npy(parity_path, field_parity)
    write_wav(pcm_path, pcm, sample_rate)
    write_json(truth_path, truth)

    tracked = [brightness_path, damage_path, parity_path, pcm_path, truth_path]
    hashes = file_hashes(data_dir, tracked)
    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "fps": fps,
        "sample_rate": sample_rate,
        "frame_count": frame_count,
        "pcm_sample_count": int(pcm.size),
        "config_sha256": sha256_file(config_path),
        "files": hashes,
        "truth": "truth/truth.json",
        "brightness": "frames/brightness.npy",
        "damage_flags": "frames/damage_flags.npy",
        "field_parity": "frames/field_parity.npy",
        "soundtrack": "audio/soundtrack.wav",
    }
    write_json(manifest_path, manifest)
    return {
        "manifest": manifest,
        "manifest_path": str(manifest_path),
        "data_hashes": all_file_hashes(data_dir),
    }


def load_generated_sample(data_dir: Path | str) -> dict[str, Any]:
    data_dir = Path(data_dir)
    manifest = read_json(data_dir / "manifest.json")
    truth = read_json(data_dir / manifest["truth"])
    brightness = np.load(data_dir / manifest["brightness"], allow_pickle=False)
    damage = np.load(data_dir / manifest["damage_flags"], allow_pickle=False)
    parity = np.load(data_dir / manifest["field_parity"], allow_pickle=False)
    from .io_utils import read_wav

    pcm, sample_rate = read_wav(data_dir / manifest["soundtrack"])
    return {
        "manifest": manifest,
        "truth": truth,
        "brightness": brightness,
        "damage_flags": damage,
        "field_parity": parity,
        "pcm": pcm,
        "sample_rate": sample_rate,
    }

