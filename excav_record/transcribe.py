"""Offline local transcriber for the synthesized trench recordings.

The "acoustic model" is a fixed deterministic syllable codebook:

* syllable bursts are located from a block-RMS envelope (one burst per
  rendered character slot), so decoded character count tracks duration;
* each burst's band spectrum is matched to the fixed character codebook by
  cosine similarity;
* inter-burst gap statistics separate normal character gaps, comma-level
  pauses and sentence-level pauses;
* segment confidence is a joint function of measured in-segment SNR and
  spectral flatness (the two quantities required by the specification);
* raw candidate text and runner-up alternatives are retained for review.

No audio is sent anywhere and no external ASR is used.
"""

from __future__ import annotations

import numpy as np

from .codebook import band_energy_vector, build_codebook, match_code
from .config import DEFAULT_CONFIG, PipelineConfig
from .content import SPEAKER_F0_HZ, all_characters
from .dsp import block_rms_envelope, estimate_f0_autocorr


def _clip01(value: float) -> float:
    return float(max(0.0, min(1.0, value)))


def confidence_from_snr_flatness(
    snr_db: float, flatness: float, cfg: PipelineConfig
) -> float:
    tc = cfg.transcribe
    snr_component = _clip01(
        (snr_db - tc.snr_bad_db) / max(1e-9, tc.snr_good_db - tc.snr_bad_db)
    )
    flat_component = _clip01(
        (tc.flatness_bad - flatness)
        / max(1e-9, tc.flatness_bad - tc.flatness_good)
    )
    return round(0.5 * snr_component + 0.5 * flat_component, 4)


class LocalTranscriber:
    def __init__(self, config: PipelineConfig = DEFAULT_CONFIG):
        self.config = config
        tc = config.transcribe
        self.chars, self.codes, self.codes_norm = build_codebook(
            all_characters(), tc
        )

    def _find_bursts(self, audio: np.ndarray) -> list[tuple[int, int]]:
        tc = self.config.transcribe
        block = tc.burst_block_samples
        rms, starts = block_rms_envelope(audio, block)
        if rms.size == 0:
            return []
        floor_rms = float(np.quantile(rms, 0.15))
        threshold = max(floor_rms * 2.2, 1e-4)
        hot = rms >= threshold
        bursts: list[tuple[int, int]] = []
        idx = 0
        n = rms.size
        while idx < n:
            if not hot[idx]:
                idx += 1
                continue
            first = idx
            while idx < n and hot[idx]:
                idx += 1
            last = idx - 1
            if last - first + 1 < tc.min_burst_blocks:
                continue
            start_sample = int(starts[first])
            last_start = int(starts[last])
            end_sample = min(
                audio.shape[0],
                last_start + min(block, audio.shape[0] - last_start),
            )
            bursts.append((start_sample, end_sample))
        return bursts

    def _decode_burst(self, audio: np.ndarray, start: int, end: int) -> dict:
        tc = self.config.transcribe
        length = end - start
        margin_trim = max(1, int(0.15 * length))
        clip = audio[start + margin_trim : end - margin_trim]
        if clip.size < 64:
            clip = audio[start:end]
        if clip.size < 32:
            return {"char": "?", "alt_char": "?", "score": 0.0, "margin": 0.0}
        windowed = clip * np.hanning(clip.size)
        fft_size = 2048
        spectrum = np.fft.rfft(windowed, n=fft_size)
        power = spectrum.real ** 2 + spectrum.imag ** 2
        freqs = np.fft.rfftfreq(fft_size, d=1.0 / self.config.sample_rate)
        band_vec = band_energy_vector(power, freqs, tc)
        best, second, best_score, margin = match_code(band_vec, self.codes_norm)
        return {
            "char": self.chars[best],
            "alt_char": self.chars[second],
            "score": round(best_score, 4),
            "margin": round(margin, 4),
        }

    def decode_audio(
        self, audio: np.ndarray, offset_samples: int = 0
    ) -> list[dict]:
        """Decode one segment's audio into sentence dictionaries."""
        tc = self.config.transcribe
        audio = np.asarray(audio, dtype=np.float64)
        bursts = self._find_bursts(audio)
        decoded = [self._decode_burst(audio, start, end) for start, end in bursts]
        n_bursts = len(bursts)
        if n_bursts == 0:
            return []

        gaps = [
            bursts[i][0] - bursts[i - 1][1] for i in range(1, n_bursts)
        ]
        median_gap = float(np.median(gaps)) if gaps else 0.0
        # Adapt the comma threshold to the segment's own cadence so noisy
        # segments (whose burst edges are eroded) do not mark every gap.
        comma_threshold = max(tc.comma_gap_samples, median_gap * 1.8)

        break_before = [False] * n_bursts
        comma_before = [False] * n_bursts
        for idx, gap in enumerate(gaps, start=1):
            if gap >= tc.sentence_gap_samples:
                break_before[idx] = True
            elif gap >= comma_threshold:
                comma_before[idx] = True

        sentences: list[dict] = []
        group_start = 0
        for boundary in range(n_bursts + 1):
            if boundary < n_bursts and not break_before[boundary]:
                continue
            group = list(range(group_start, boundary))
            group_start = boundary
            if not group:
                continue

            chars = [decoded[j]["char"] for j in group]
            alt_chars = [decoded[j]["alt_char"] for j in group]
            margins = [decoded[j]["margin"] for j in group]
            scores = [decoded[j]["score"] for j in group]
            first_start = offset_samples + bursts[group[0]][0]
            last_end = offset_samples + bursts[group[-1]][1]
            ambiguous_positions = [
                k for k, margin in enumerate(margins) if margin < tc.margin_ambiguous
            ]
            display_parts: list[str] = []
            alt_parts: list[str] = []
            for k, global_idx in enumerate(group):
                if comma_before[global_idx]:
                    display_parts.append("，")
                    alt_parts.append("，")
                display_parts.append(chars[k])
                alt_parts.append(
                    alt_chars[k] if k in ambiguous_positions else chars[k]
                )

            sentences.append(
                {
                    "text": "".join(display_parts) + "。",
                    "raw_text": "".join(chars),
                    "alternative_text": "".join(alt_parts) + "。",
                    "chars": chars,
                    "start_sample": int(first_start),
                    "end_sample": int(last_end),
                    "char_count": len(chars),
                    "mean_score": round(float(np.mean(scores)), 4),
                    "mean_margin": round(float(np.mean(margins)), 4),
                    "min_margin": round(float(np.min(margins)), 4),
                    "ambiguous_char_positions": ambiguous_positions,
                }
            )
        return sentences

    def transcribe_segment(self, track: np.ndarray, seg: dict) -> dict:
        """Transcribe one detected segment and compute its confidence."""
        start = int(seg["start_sample"])
        end = int(seg["end_sample"])
        segment_audio = np.asarray(track[start:end], dtype=np.float64)
        sentences = self.decode_audio(segment_audio, offset_samples=start)

        block = self.config.transcribe.burst_block_samples
        block_rms, _ = block_rms_envelope(segment_audio, block)
        if block_rms.size:
            # Robust speech/background contrast: quiet blocks estimate the
            # local background (room tone + any noise bed), upper-quartile
            # blocks estimate typical syllable level.  Stable for short acks.
            noise_rms = float(np.quantile(block_rms, 0.10))
            speech_rms = float(np.quantile(block_rms, 0.75))
            snr_db = float(
                20.0
                * np.log10(max(speech_rms, 1e-9) / max(noise_rms, 1e-9))
            )
        else:
            snr_db = float(seg.get("snr_db", 0.0))

        full_text = "".join(sent["text"] for sent in sentences)
        alternative_text = "".join(
            sent["alternative_text"] for sent in sentences
        )
        mean_margin = (
            round(float(np.mean([sent["mean_margin"] for sent in sentences])), 4)
            if sentences
            else 0.0
        )
        min_margin = (
            round(float(min(sent["min_margin"] for sent in sentences)), 4)
            if sentences
            else 0.0
        )
        mean_score = (
            round(float(np.mean([sent["mean_score"] for sent in sentences])), 4)
            if sentences
            else 0.0
        )
        confidence = confidence_from_snr_flatness(
            snr_db, float(seg.get("flatness", 1.0)), self.config
        )
        f0 = estimate_f0_autocorr(segment_audio, self.config.sample_rate)
        speaker_guess = self._guess_speaker(f0)
        return {
            "transcript_text": full_text,
            "candidate_text": full_text,
            "alternative_text": alternative_text,
            "sentences": sentences,
            "char_count": sum(sent["char_count"] for sent in sentences),
            "snr_db": round(snr_db, 4),
            "decode_mean_score": mean_score,
            "decode_mean_margin": mean_margin,
            "decode_min_margin": min_margin,
            "confidence": confidence,
            "needs_review": bool(
                confidence < self.config.transcribe.conf_low_threshold
            ),
            "f0_hz": round(f0, 2),
            "speaker_guess": speaker_guess,
        }

    @staticmethod
    def _guess_speaker(f0_hz: float) -> str:
        if f0_hz <= 0:
            return "unknown"
        return min(
            SPEAKER_F0_HZ,
            key=lambda name: abs(SPEAKER_F0_HZ[name] - f0_hz),
        )
