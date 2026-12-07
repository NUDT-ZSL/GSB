"""Fixed-seed synthesis of the mono trench-narration benchmark samples.

The audio is a deterministic, speech-like signal built from the field script:
each Chinese character / token is rendered as a syllable (harmonic source with
a speaker F0, codebook-shaped spectral envelope and a consonant onset burst).
Continuous colored room tone forms the background noise floor; designated
segments get a louder site-noise bed.  Exact segment ranges, sentence
articulation ranges and repeat correspondence are written to ``truth.json``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import PIPELINE_VERSION
from .audioio import write_wav_mono
from .codebook import char_band_code
from .config import BATCH_SPECS, DEFAULT_CONFIG, SAMPLE_RATE, batch_dir_name
from .content import SCRIPTS, SPEAKER_F0_HZ, SPEAKER_LABEL, Cue

HOP = DEFAULT_CONFIG.vad.frame_shift
SYLLABLE_SAMPLES = DEFAULT_CONFIG.transcribe.syllable_hop * HOP
CHAR_SLOT_SAMPLES = DEFAULT_CONFIG.transcribe.char_slot_hop * HOP
COMMA_EXTRA_SAMPLES = DEFAULT_CONFIG.transcribe.comma_extra_hop * HOP
SENTENCE_EXTRA_SAMPLES = DEFAULT_CONFIG.transcribe.sentence_extra_hop * HOP

AMBIENT_RMS = 0.0085
HISS_RMS = 0.0016
SYLLABLE_TARGET_RMS = 0.16
SITE_BED_RMS = 0.075
CODE_MARKER_LEVEL = 0.55
VOICE_LEVEL = 0.38

_COMMA_PUNCT = set("，、；：,;:%")
_SENTENCE_PUNCT = set("。！？.!?")


def _is_rendered_char(ch: str) -> bool:
    return not (ch in _COMMA_PUNCT or ch in _SENTENCE_PUNCT or ch.isspace())


def measure_text_samples(text: str) -> int:
    """Total hop-aligned span of a cue in samples (same model as rendering)."""
    hops = 0
    for ch in text:
        if ch in _SENTENCE_PUNCT:
            hops += DEFAULT_CONFIG.transcribe.sentence_extra_hop
        elif ch in _COMMA_PUNCT:
            hops += DEFAULT_CONFIG.transcribe.comma_extra_hop
        elif not ch.isspace():
            hops += DEFAULT_CONFIG.transcribe.char_slot_hop
    return hops * HOP


def _colored_noise(rng: np.random.Generator, n: int, tau: float) -> np.ndarray:
    white = rng.standard_normal(n)
    kernel_len = max(4, int(tau * 4))
    kernel = np.exp(-np.arange(kernel_len) / max(tau, 0.5))
    kernel /= kernel.sum()
    return np.convolve(white, kernel, mode="same")


def _render_syllable(
    ch: str, speaker: str, cue_rng: np.random.Generator
) -> np.ndarray:
    n = SYLLABLE_SAMPLES
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    f0 = SPEAKER_F0_HZ[speaker]
    src = np.zeros(n, dtype=np.float64)
    for harmonic in range(1, 9):
        phase = cue_rng.uniform(0.0, 2.0 * np.pi)
        src += (1.0 / harmonic) * np.sin(
            2.0 * np.pi * harmonic * f0 * t + phase
        )

    code = char_band_code(ch, DEFAULT_CONFIG.transcribe.band_count)
    centers = np.linspace(
        DEFAULT_CONFIG.transcribe.band_f_low_hz,
        DEFAULT_CONFIG.transcribe.band_f_high_hz,
        DEFAULT_CONFIG.transcribe.band_count,
    )

    # Code markers: one tonal component per band with amplitude sqrt(code),
    # so the measured band POWER pattern is proportional to the code vector
    # the decoder matches against.  The harmonic source adds speech-like
    # timbre but is kept below the code signature.
    markers = np.zeros(n, dtype=np.float64)
    for band_idx, center_hz in enumerate(centers):
        amplitude = np.sqrt(max(code[band_idx], 0.0)) * CODE_MARKER_LEVEL
        phase = cue_rng.uniform(0.0, 2.0 * np.pi)
        markers += amplitude * np.sin(2.0 * np.pi * center_hz * t + phase)

    voice = src

    envelope = np.ones(n, dtype=np.float64)
    attack = int(0.006 * SAMPLE_RATE)
    release = int(0.025 * SAMPLE_RATE)
    envelope[:attack] = np.linspace(0.0, 1.0, attack)
    envelope[-release:] = np.linspace(1.0, 0.0, release)
    syllable = (VOICE_LEVEL * voice + markers) * envelope

    burst_n = int(0.035 * SAMPLE_RATE)
    burst = cue_rng.standard_normal(burst_n)
    burst = np.diff(burst, prepend=burst[0])
    burst_env = np.exp(-np.arange(burst_n) / (0.012 * SAMPLE_RATE))
    burst = burst * burst_env * 0.28
    syllable[:burst_n] += burst

    rms = float(np.sqrt(np.mean(syllable * syllable)) + 1e-12)
    syllable *= SYLLABLE_TARGET_RMS / rms
    return syllable


def _render_cue(
    cue: Cue, seed: int, cue_index: int
) -> tuple[np.ndarray, list[dict], list[dict]]:
    """Render one cue; return ``(audio, char_events, sentence_truth)``."""
    cue_rng = np.random.default_rng(seed * 100003 + cue_index * 7919 + 17)
    total = measure_text_samples(cue.text)
    audio = np.zeros(total, dtype=np.float64)
    char_events: list[dict] = []
    sentences: list[dict] = []
    cursor_hops = 0
    sent_chars: list[str] = []
    sent_first_hop: int | None = None
    sent_last_end_hop = 0
    sent_index = 0

    def close_sentence(terminator: str) -> None:
        nonlocal sent_chars, sent_first_hop, sent_last_end_hop, sent_index
        if sent_chars:
            sent_index += 1
            start_sample = sent_first_hop * HOP if sent_first_hop is not None else 0
            end_sample = sent_last_end_hop * HOP
            sentences.append(
                {
                    "sent_index": sent_index,
                    "text": "".join(sent_chars) + terminator,
                    "chars": list(sent_chars),
                    "start_sample": int(start_sample),
                    "end_sample": int(end_sample),
                    "start_ms": round(start_sample * 1000.0 / SAMPLE_RATE, 3),
                    "end_ms": round(end_sample * 1000.0 / SAMPLE_RATE, 3),
                }
            )
        sent_chars = []
        sent_first_hop = None
        sent_last_end_hop = 0

    for ch in cue.text:
        if ch in _SENTENCE_PUNCT:
            cursor_hops += DEFAULT_CONFIG.transcribe.sentence_extra_hop
            close_sentence(ch)
        elif ch in _COMMA_PUNCT:
            cursor_hops += DEFAULT_CONFIG.transcribe.comma_extra_hop
        elif ch.isspace():
            continue
        else:
            if sent_first_hop is None:
                sent_first_hop = cursor_hops
            syllable = _render_syllable(ch, cue.speaker, cue_rng)
            pos = cursor_hops * HOP
            audio[pos : pos + syllable.shape[0]] += syllable
            char_events.append(
                {
                    "char": ch,
                    "start_sample": int(pos),
                    "end_sample": int(pos + SYLLABLE_SAMPLES),
                }
            )
            sent_chars.append(ch)
            sent_last_end_hop = cursor_hops + DEFAULT_CONFIG.transcribe.syllable_hop
            cursor_hops += DEFAULT_CONFIG.transcribe.char_slot_hop
    close_sentence("。")
    if not sentences:
        # Defensive: a cue without any rendered character is still represented.
        sentences.append(
            {
                "sent_index": 1,
                "text": cue.text,
                "chars": [],
                "start_sample": 0,
                "end_sample": total,
                "start_ms": 0.0,
                "end_ms": round(total * 1000.0 / SAMPLE_RATE, 3),
            }
        )
    return audio, char_events, sentences


def _sample_gap_samples(rng: np.random.Generator, gap_ms: tuple[int, int]) -> int:
    lo, hi = gap_ms
    gap_ms_value = int(rng.integers(lo, hi + 1))
    gap_hops = int(round(gap_ms_value * SAMPLE_RATE / 1000.0 / HOP))
    return max(HOP, gap_hops * HOP)


def generate_batch(spec: dict, data_dir: str | Path) -> dict:
    batch_id = spec["batch_id"]
    seed = int(spec["seed"])
    bundle = SCRIPTS[batch_id]
    script: list[Cue] = bundle["script"]
    tail_range = bundle["tail_ms"]

    batch_dir = Path(data_dir) / batch_dir_name(batch_id, seed)
    batch_dir.mkdir(parents=True, exist_ok=True)

    place_rng = np.random.default_rng(seed)
    placements: list[dict] = []
    prev_speech_end = 0
    max_buffer_end = 0
    for idx, cue in enumerate(script, start=1):
        gap_samples = _sample_gap_samples(place_rng, cue.gap_ms)
        audio, char_events, sentences = _render_cue(cue, seed, idx)
        speech_start = prev_speech_end + gap_samples
        speech_end_local = max(
            (int(event["end_sample"]) for event in char_events), default=audio.shape[0]
        )
        speech_end = speech_start + speech_end_local
        buffer_end = speech_start + audio.shape[0]
        max_buffer_end = max(max_buffer_end, buffer_end)
        placements.append(
            {
                "seg_id": idx,
                "cue": cue,
                "origin_sample": int(speech_start),
                "start_sample": int(speech_start),
                "end_sample": int(speech_end),
                "audio": audio,
                "char_events": char_events,
                "sentences": sentences,
                "gap_before_samples": int(gap_samples),
            }
        )
        prev_speech_end = speech_end

    tail_gap = _sample_gap_samples(place_rng, tail_range)
    n_samples = int(max_buffer_end + tail_gap)

    amb_rng = np.random.default_rng(seed ^ 0x51A7E11)
    room = _colored_noise(amb_rng, n_samples, tau=9.0)
    room_rms = float(np.sqrt(np.mean(room * room)) + 1e-12)
    room *= AMBIENT_RMS / room_rms
    hiss = amb_rng.standard_normal(n_samples) * HISS_RMS
    track = room + hiss

    for placement in placements:
        origin = placement["origin_sample"]
        audio = placement["audio"]
        track[origin : origin + audio.shape[0]] += audio
        if placement["cue"].noise == "site":
            start = placement["start_sample"]
            end = placement["end_sample"]
            seg_len = end - start
            bed_rng = np.random.default_rng(seed * 31 + placement["seg_id"] * 101)
            broadband = bed_rng.standard_normal(seg_len)
            rumble = _colored_noise(bed_rng, seg_len, tau=42.0)
            bed = 0.55 * broadband + 1.6 * rumble
            bed_rms = float(np.sqrt(np.mean(bed * bed)) + 1e-12)
            bed *= SITE_BED_RMS / bed_rms
            fade = min(int(0.012 * SAMPLE_RATE), seg_len // 4)
            bed[:fade] *= np.linspace(0.0, 1.0, fade)
            bed[-fade:] *= np.linspace(1.0, 0.0, fade)
            track[start:end] += bed

    peak = float(np.max(np.abs(track)))
    track *= 0.9 / max(peak, 1e-9)
    track = track.astype(np.float32)

    wav_path = batch_dir / "recording.wav"
    write_wav_mono(wav_path, track, SAMPLE_RATE)

    truth_segments = []
    for placement in placements:
        cue: Cue = placement["cue"]
        start = placement["start_sample"]
        end = placement["end_sample"]
        truth_sentences = []
        for sent in placement["sentences"]:
            truth_sentences.append(
                {
                    "sent_index": sent["sent_index"],
                    "text": sent["text"],
                    "chars": sent["chars"],
                    "start_sample": int(start + sent["start_sample"]),
                    "end_sample": int(start + sent["end_sample"]),
                    "start_ms": round(
                        (start + sent["start_sample"]) * 1000.0 / SAMPLE_RATE, 3
                    ),
                    "end_ms": round(
                        (start + sent["end_sample"]) * 1000.0 / SAMPLE_RATE, 3
                    ),
                }
            )
        truth_segments.append(
            {
                "seg_id": placement["seg_id"],
                "speaker": cue.speaker,
                "speaker_label": SPEAKER_LABEL[cue.speaker],
                "f0_hz": SPEAKER_F0_HZ[cue.speaker],
                "kind": cue.kind,
                "text": cue.text,
                "noise_profile": cue.noise,
                "start_sample": start,
                "end_sample": end,
                "start_ms": round(start * 1000.0 / SAMPLE_RATE, 3),
                "end_ms": round(end * 1000.0 / SAMPLE_RATE, 3),
                "gap_before_samples": placement["gap_before_samples"],
                "gap_before_ms": round(
                    placement["gap_before_samples"] * 1000.0 / SAMPLE_RATE, 3
                ),
                "sentences": truth_sentences,
            }
        )

    truth = {
        "format": "excav-record-truth/1",
        "batch_id": batch_id,
        "title": spec["title"],
        "kind": spec["kind"],
        "seed": seed,
        "generator_version": PIPELINE_VERSION,
        "sample_rate": SAMPLE_RATE,
        "frame_len": DEFAULT_CONFIG.vad.frame_len,
        "frame_shift": HOP,
        "timing_model": {
            "syllable_hop": DEFAULT_CONFIG.transcribe.syllable_hop,
            "char_slot_hop": DEFAULT_CONFIG.transcribe.char_slot_hop,
            "comma_extra_hop": DEFAULT_CONFIG.transcribe.comma_extra_hop,
            "sentence_extra_hop": DEFAULT_CONFIG.transcribe.sentence_extra_hop,
        },
        "n_samples": int(n_samples),
        "duration_sec": round(n_samples / SAMPLE_RATE, 6),
        "audio_file": "recording.wav",
        "segments": truth_segments,
        "repeat_pairs": [dict(pair) for pair in bundle["repeat_pairs"]],
    }
    truth_path = batch_dir / "truth.json"
    with open(truth_path, "w", encoding="utf-8") as handle:
        json.dump(truth, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    return {
        "batch_id": batch_id,
        "batch_dir": str(batch_dir),
        "wav_path": str(wav_path),
        "truth_path": str(truth_path),
        "truth": truth,
    }


def generate_all(data_dir: str | Path) -> list[dict]:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    return [generate_batch(spec, data_dir) for spec in BATCH_SPECS]
