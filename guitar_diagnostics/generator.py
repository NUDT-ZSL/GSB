"""Deterministic PCM speech generator with embedded ground truth."""

from __future__ import annotations

import hashlib
import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .templates import canonical_json_bytes, library_hash
from .workspace import POSITIONS, Workspace, load_rounds

SAMPLE_RATE = 16000
LEAD_SILENCE_S = 0.080
TRAIL_SILENCE_S = 0.080
INTER_PHONE_GAP_S = 0.045
BACKGROUND_NOISE_RMS = 0.0014
SIGNAL_RMS = 0.085


def generate_all(
    ws: Workspace,
    *,
    force: bool = False,
    compare_existing: bool = False,
    seed: int | None = None,
) -> dict[str, Any]:
    """Generate every recording described by the local round configuration."""

    rounds = load_rounds(ws.rounds_path)
    templates = _load_templates(ws)
    if seed is not None and int(seed) != int(rounds["seed"]):
        raise ValueError(
            f"种子冲突: 配置为 {rounds['seed']}，命令行请求为 {seed}"
        )
    ws.mkdirs()
    manifest: list[dict[str, Any]] = []
    unchanged = 0
    for recording in rounds["recordings"]:
        wav_path = ws.wav_dir / f"{recording['recording_id']}.wav"
        meta_path = ws.metadata_dir / f"{recording['recording_id']}.json"
        audio, metadata = synthesize_recording(recording, templates, rounds)
        if compare_existing and wav_path.exists() and meta_path.exists():
            old_audio = wav_path.read_bytes()
            old_meta = meta_path.read_bytes()
            new_audio_bytes = _wav_bytes(audio, SAMPLE_RATE)
            new_meta_bytes = canonical_json_bytes(metadata)
            if old_audio != new_audio_bytes or old_meta != new_meta_bytes:
                raise RuntimeError(f"{recording['recording_id']} 重跑结果不是逐字节一致")
            unchanged += 1
            if not force:
                manifest.append(_manifest_row(wav_path, meta_path))
                continue
        _write_wav(wav_path, audio, SAMPLE_RATE)
        meta_path.write_bytes(canonical_json_bytes(metadata))
        manifest.append(_manifest_row(wav_path, meta_path))

    manifest_value = {
        "schema_version": "1.0",
        "generator": "deterministic_formant_synthesis",
        "config_seed": rounds["seed"],
        "sample_rate": SAMPLE_RATE,
        "template_library_hash": library_hash(templates),
        "recording_count": len(manifest),
        "unchanged_on_recheck": unchanged,
        "recordings": manifest,
    }
    (ws.generated_dir / "manifest.json").write_bytes(
        canonical_json_bytes(manifest_value)
    )
    return manifest_value


def synthesize_recording(
    recording: dict[str, Any],
    templates: dict[str, Any],
    rounds: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    """Return deterministic int16 PCM and its truth sidecar."""

    if recording.get("position") not in POSITIONS:
        raise ValueError(
            f"录音 {recording.get('recording_id')} 的 position 非法: "
            f"{recording.get('position')!r}"
        )
    phones = recording.get("target_sequence")
    if not isinstance(phones, list) or not phones:
        raise ValueError(
            f"录音 {recording.get('recording_id')} 的 target_sequence 不能为空"
        )
    seed = int(recording["seed"])
    rng = np.random.Generator(np.random.PCG64(seed))

    lead = int(round(LEAD_SILENCE_S * SAMPLE_RATE))
    gap = int(round(INTER_PHONE_GAP_S * SAMPLE_RATE))
    trail = int(round(TRAIL_SILENCE_S * SAMPLE_RATE))
    speech_total = lead
    phone_lengths: list[int] = []
    for phone in phones:
        duration = float(phone.get("duration_sec", 0.0))
        if not np.isfinite(duration) or duration <= 0.08 or duration > 2.0:
            raise ValueError(
                f"录音 {recording['recording_id']} phone "
                f"{phone.get('phone_index')} 时长越界: {duration}"
            )
        length = int(round(duration * SAMPLE_RATE))
        phone_lengths.append(length)
        speech_total += length
    speech_total += gap * (len(phones) - 1) + trail

    # Background noise exists in every sample, including the silent margins.
    audio = rng.normal(0.0, BACKGROUND_NOISE_RMS, speech_total).astype(np.float64)
    phone_truth: list[dict[str, Any]] = []
    speech_start = lead
    current = lead
    for phone_position, phone in enumerate(phones):
        phone_index = int(phone.get("phone_index", phone_position))
        produced_side = phone.get("produced_side")
        intended_side = phone.get("intended_side")
        if produced_side not in ("A", "B") or intended_side not in ("A", "B"):
            raise ValueError(
                f"录音 {recording['recording_id']} phone {phone_index} "
                f"side 必须为 A/B"
            )
        pair = _pair_for(phone["pair_id"], templates)
        produced_template = _template_for(
            phone.get("template_id"), pair, produced_side, phone_index, recording
        )
        intended_template = pair["side_a" if intended_side == "A" else "side_b"]
        opposite_side = "B" if produced_side == "A" else "A"
        opposite_template = pair["side_a" if opposite_side == "A" else "side_b"]
        mix = float(phone.get("ambiguity_mix", 0.0))
        if not 0.0 <= mix <= 1.0:
            raise ValueError(
                f"录音 {recording['recording_id']} phone {phone_index} "
                f"ambiguity_mix 越界: {mix}"
            )
        start = current
        end = start + phone_lengths[phone_position]
        phone_audio = _render_phone(
            phone=phone,
            produced_template=produced_template,
            opposite_template=opposite_template,
            ambiguity_mix=mix,
            position=recording["position"],
            sample_rate=SAMPLE_RATE,
            rng=rng,
        )
        audio[start:end] += phone_audio
        current = end + gap

        formant_trace = _effective_formant_track(
            phone, produced_template, opposite_template, mix
        )
        profile = np.asarray(produced_template["octave_bands_db"], dtype=np.float64)
        if mix:
            profile = (
                (1.0 - mix) * profile
                + mix * np.asarray(opposite_template["octave_bands_db"], dtype=np.float64)
            )
        phone_truth.append(
            {
                "phone_index": phone_index,
                "phoneme": phone.get("phoneme", intended_template["phoneme"]),
                "pair_id": pair["pair_id"],
                "category_id": pair["category_id"],
                "category": pair["category"],
                "intended_side": intended_side,
                "intended_phoneme": intended_template["phoneme"],
                "true_side": produced_side,
                "true_side_key": produced_side,
                "true_side_label": produced_template["phoneme"],
                "produced_side": produced_side,
                "true_confusion": produced_side != intended_side,
                "true_confusion_category": (
                    pair["category"] if produced_side != intended_side else None
                ),
                "true_confusion_with": (
                    {"A": "B", "B": "A"}[intended_side]
                    if produced_side != intended_side
                    else None
                ),
                "template_id": produced_template["template_id"],
                "alternative_template_id": opposite_template["template_id"],
                "intended_template_id": intended_template["template_id"],
                "ambiguity_mix": mix,
                "snr_db": float(phone["snr_db"]),
                "f0_hz": [float(value) for value in phone["f0_hz"]],
                "formants_hz": [
                    [float(value) for value in row] for row in phone["formants_hz"]
                ],
                "effective_formants_hz": [
                    [round(float(value), 5) for value in row] for row in formant_trace
                ],
                "expected_duration_s": float(phone["duration_sec"]),
                "actual_duration_s": round((end - start) / SAMPLE_RATE, 6),
                "true_start_sample": start,
                "true_end_sample": end,
                "true_duration_samples": end - start,
                "octave_profile_signature_db": [
                    round(float(value), 5) for value in profile
                ],
            }
        )
    speech_end = current - gap
    # Keep truthful outer speech boundaries in the sidecar, while render_trace
    # records both interpolation and sample-index bounds for validation.
    boundaries_by_phone: list[list[int]] = []
    for phone_position, truth_phone in enumerate(phone_truth):
        start = int(truth_phone["true_start_sample"])
        end = int(truth_phone["true_end_sample"])
        boundaries_by_phone.append([start, end])
        truth_phone["render_interpolation_samples"] = [start, end]

    long_phone = max(phone_lengths)
    metadata: dict[str, Any] = {
        "schema_version": "1.0",
        "recording_id": recording["recording_id"],
        "luthier_id": recording["luthier_id"],
        "round_id": recording["round_id"],
        "position": recording["position"],
        "position_label": POSITIONS[recording["position"]],
        "sample_rate": SAMPLE_RATE,
        "channels": 1,
        "pcm_encoding": "PCM_S16LE",
        "total_samples": int(audio.size),
        "generator": {
            "name": "deterministic_formant_synthesis",
            "seed": seed,
            "config_hash": hashlib.sha256(
                canonical_json_bytes(recording)
            ).hexdigest(),
            "template_library_hash": library_hash(templates),
            "template_library_version": templates["schema_version"],
            "round_config_seed": rounds["seed"],
            "background_noise_rms": BACKGROUND_NOISE_RMS,
            "lead_silence_samples": lead,
            "trail_silence_samples": trail,
            "inter_phone_gap_samples": gap,
        },
        "cavity": dict(recording["cavity"]),
        "target_sequence": [
            {
                "phone_index": int(phone["phone_index"]),
                "phoneme": phone["phoneme"],
                "pair_id": phone["pair_id"],
                "intended_side": phone.get("intended_side"),
                "produced_side": phone.get("produced_side"),
                "template_id": phone["template_id"],
                "f0_hz": phone["f0_hz"],
                "formants_hz": phone["formants_hz"],
                "duration_sec": phone["duration_sec"],
                "snr_db": phone["snr_db"],
                "ambiguity_mix": phone.get("ambiguity_mix", 0.0),
            }
            for phone in phones
        ],
        "phones": phone_truth,
        "true_boundaries": [int(phone["true_start_sample"]) for phone in phone_truth]
        + [int(audio.size) - trail],
        "true_phone_boundaries": boundaries_by_phone,
        "speech_start_sample": int(speech_start),
        "speech_end_sample": int(speech_end),
        "render_trace": {
            "formant_interpolation": [
                {
                    "phone_index": int(phone["phone_index"]),
                    "sample_bounds": [
                        int(phone["true_start_sample"]),
                        int(phone["true_end_sample"]),
                    ],
                    "index_bounds": [0, int(phone_lengths[i]) - 1],
                    "normalized_bounds": [0.0, 1.0],
                    "formant_track_points": 3,
                }
                for i, phone in enumerate(phone_truth)
            ],
            "max_index": max(0, int(audio.size) - 1),
            "max_formant_point_index": long_phone - 1,
        },
    }
    pcm = np.clip(audio * 32767.0, -32768.0, 32767.0).astype(np.int16)
    return pcm, metadata


def _render_phone(
    *,
    phone: dict[str, Any],
    produced_template: dict[str, Any],
    opposite_template: dict[str, Any],
    ambiguity_mix: float,
    position: str,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    duration = float(phone["duration_sec"])
    length = int(round(duration * sample_rate))
    phase_position = np.linspace(0.0, 1.0, length, endpoint=True)

    formants = np.asarray(phone["formants_hz"], dtype=np.float64)
    if formants.shape != (3, 3):
        raise ValueError("每音素 formants_hz 必须是 3x3")
    produced_track = np.asarray(produced_template["formants_hz"], dtype=np.float64)
    opposite_track = np.asarray(opposite_template["formants_hz"], dtype=np.float64)
    effective_signature = (1.0 - ambiguity_mix) * produced_track
    effective_signature += ambiguity_mix * opposite_track
    neutral_mean = np.asarray((450.0, 1600.0, 2700.0), dtype=np.float64)
    cavity_offset = np.mean(formants, axis=0) - neutral_mean
    target_track = effective_signature + cavity_offset
    interpolated_formants = np.empty((length, 3), dtype=np.float64)
    for formant_index in range(3):
        interpolated_formants[:, formant_index] = _interpolate_track(
            target_track[:, formant_index], phase_position
        )

    f0_hz = np.asarray(phone["f0_hz"], dtype=np.float64)
    if f0_hz.shape != (2,) or np.any(f0_hz <= 40.0):
        raise ValueError("每音素 f0_hz 必须是两个正频率")
    instantaneous_f0 = f0_hz[0] + (f0_hz[1] - f0_hz[0]) * phase_position
    phase = 2.0 * np.pi * np.cumsum(instantaneous_f0) / sample_rate

    voicing = (1.0 - ambiguity_mix) * float(
        produced_template["voicing_strength"]
    ) + ambiguity_mix * float(opposite_template["voicing_strength"])
    aspiration = (1.0 - ambiguity_mix) * float(
        produced_template["aspiration_strength"]
    ) + ambiguity_mix * float(opposite_template["aspiration_strength"])

    # The harmonic source carries the formant resonances.
    harmonic_signal = np.zeros(length, dtype=np.float64)
    mean_formants = np.mean(interpolated_formants, axis=0)
    max_harmonic = int(math.floor(0.46 * sample_rate / float(np.mean(instantaneous_f0))))
    for harmonic in range(1, max_harmonic + 1):
        frequency = harmonic * instantaneous_f0
        amplitude = np.zeros(length, dtype=np.float64)
        for formant, strength in zip(
            mean_formants, (1.5, 2.3, 1.9), strict=True
        ):
            bandwidth = max(100.0, formant * 0.10)
            amplitude += strength * np.exp(
                -0.5 * ((frequency - formant) / bandwidth) ** 2
            )
        amplitude *= 1.0 / (harmonic ** 0.85)
        harmonic_signal += amplitude * np.sin(harmonic * phase)
    harmonic_signal *= voicing

    # Aspiration is noise whose spectrum follows the same formant envelope,
    # with an additional high-frequency emphasis.
    white = rng.normal(0.0, 1.0, length)
    noise_spectrum = np.fft.rfft(white)
    frequencies = np.fft.rfftfreq(length, d=1.0 / sample_rate)
    shape = np.zeros_like(frequencies)
    for formant in mean_formants:
        bandwidth = max(140.0, formant * 0.16)
        shape += np.exp(-0.5 * ((frequencies - formant) / bandwidth) ** 2)
    shape += 0.35 * (frequencies / max(frequencies[-1], 1.0)) ** 0.7
    aspiration_signal = np.fft.irfft(noise_spectrum * shape, n=length)
    aspiration_signal *= aspiration

    raw = harmonic_signal + 0.65 * aspiration_signal
    # Remove DC and normalize before applying the deterministic channel model.
    raw -= np.mean(raw)
    rms = float(np.sqrt(np.mean(raw * raw) + 1e-12))
    raw = raw / rms * SIGNAL_RMS
    raw = _position_filter(raw, sample_rate, position)
    rms = float(np.sqrt(np.mean(raw * raw) + 1e-12))
    if rms > 0:
        raw /= rms
    envelope = np.ones(length, dtype=np.float64)
    fade = min(int(0.008 * sample_rate), length // 3)
    if fade > 1:
        ramp = np.linspace(0.0, 1.0, fade)
        envelope[:fade] = ramp
        envelope[-fade:] = ramp[::-1]
    signal = raw * envelope * SIGNAL_RMS
    snr_db = float(phone["snr_db"])
    noise_rms = SIGNAL_RMS / (10.0 ** (snr_db / 20.0))
    signal += rng.normal(0.0, noise_rms, length)
    return signal


def _position_filter(signal: np.ndarray, sample_rate: int, position: str) -> np.ndarray:
    spectrum = np.fft.rfft(signal)
    frequencies = np.fft.rfftfreq(signal.size, d=1.0 / sample_rate)
    if position == "occluded":
        response = 1.0 / (1.0 + (frequencies / 2450.0) ** 2)
        response += 0.08 * np.exp(-0.5 * ((frequencies - 380.0) / 140.0) ** 2)
    else:
        response = 1.0 + 0.16 * np.exp(-0.5 * ((frequencies - 130.0) / 75.0) ** 2)
        response += 0.08 * np.exp(-0.5 * ((frequencies - 3300.0) / 420.0) ** 2)
        response /= 1.0 + (frequencies / 7000.0) ** 2
    return np.fft.irfft(spectrum * response, n=signal.size)


def _effective_formant_track(
    phone: dict[str, Any],
    produced_template: dict[str, Any],
    opposite_template: dict[str, Any],
    ambiguity_mix: float,
) -> np.ndarray:
    formants = np.asarray(phone["formants_hz"], dtype=np.float64)
    produced_track = np.asarray(produced_template["formants_hz"], dtype=np.float64)
    opposite_track = np.asarray(opposite_template["formants_hz"], dtype=np.float64)
    signature = (1.0 - ambiguity_mix) * produced_track + ambiguity_mix * opposite_track
    cavity_offset = np.mean(formants, axis=0) - np.asarray(
        (450.0, 1600.0, 2700.0), dtype=np.float64
    )
    return signature + cavity_offset


def _interpolate_track(points: np.ndarray, phases: np.ndarray) -> np.ndarray:
    source = np.asarray((0.0, 0.5, 1.0), dtype=np.float64)
    return np.interp(phases, source, points)


def _pair_for(pair_id: str, templates: dict[str, Any]) -> dict[str, Any]:
    for pair in templates["pairs"]:
        if pair["pair_id"] == pair_id:
            return pair
    raise ValueError(f"模板库中不存在音素对 {pair_id}")


def _template_for(
    template_id: str | None,
    pair: dict[str, Any],
    side: str,
    phone_index: int,
    recording: dict[str, Any],
) -> dict[str, Any]:
    if not template_id:
        raise ValueError(
            f"录音 {recording['recording_id']} phone {phone_index} 缺失模板编号"
        )
    expected = pair["side_a" if side == "A" else "side_b"]
    if template_id != expected["template_id"]:
        raise ValueError(
            f"录音 {recording['recording_id']} phone {phone_index} 模板编号 "
            f"{template_id} 与 {expected['template_id']} 不符"
        )
    return expected


def _wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    import io

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(audio.astype("<i2", copy=False).tobytes())
    return buffer.getvalue()


def _write_wav(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    path.write_bytes(_wav_bytes(audio, sample_rate))


def _load_templates(ws: Workspace) -> dict[str, Any]:
    with ws.templates_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _manifest_row(wav_path: Path, meta_path: Path) -> dict[str, Any]:
    return {
        "recording_id": wav_path.stem,
        "wav_path": str(wav_path),
        "metadata_path": str(meta_path),
        "wav_sha256": _sha256_file(wav_path),
        "metadata_sha256": _sha256_file(meta_path),
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()

