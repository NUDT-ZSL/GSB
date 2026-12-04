"""Energy-based voice activity detection with gap merging.

Returns frame-level speech masks and merged speech segments expressed both in
frame indices and samples.  The threshold is adaptive to the recording's noise
floor (15th percentile frame RMS) with an absolute floor so that near-silent
fixtures are detected as having no speech.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SpeechSegment:
    start_frame: int   # inclusive frame index (frame start sample = start_frame * shift)
    end_frame: int     # inclusive last speech frame
    start_sample: int
    end_sample: int    # sample of the end of the last frame window


@dataclass
class VadResult:
    mask: np.ndarray          # (T,) bool per feature frame
    threshold: float
    noise_floor: float
    segments: list[SpeechSegment]

    @property
    def has_speech(self) -> bool:
        return bool(self.segments)


def detect_speech(rms: np.ndarray, frame_length: int, frame_shift: int,
                  *, noise_percentile: float = 15.0,
                  floor_rms: float = 0.012,
                  sensitivity: float = 4.0,
                  close_gap_frames: int = 4,
                  merge_gap_frames: int = 18) -> VadResult:
    rms = np.asarray(rms, dtype=np.float64)
    if rms.size == 0:
        return VadResult(mask=np.zeros(0, dtype=bool), threshold=floor_rms,
                         noise_floor=0.0, segments=[])
    noise_floor = float(np.percentile(rms, noise_percentile))
    threshold = max(floor_rms, noise_floor * sensitivity)
    mask = rms > threshold

    # Collect raw runs.
    runs: list[list[int]] = []
    idx = np.where(mask)[0]
    if idx.size:
        start = int(idx[0]); prev = int(idx[0])
        for t in idx[1:]:
            t = int(t)
            if t - prev > 1:
                runs.append([start, prev])
                start = t
            prev = t
        runs.append([start, prev])

    # Merge runs separated by short gaps (stop closures, inter-word pauses stay
    # inside one detected speech segment so the aligner can model pause states).
    merged: list[list[int]] = []
    for run in runs:
        if merged and run[0] - merged[-1][1] - 1 <= merge_gap_frames:
            merged[-1][1] = run[1]
        else:
            merged.append(run)

    segments = [
        SpeechSegment(start_frame=a, end_frame=b,
                      start_sample=a * frame_shift,
                      end_sample=b * frame_shift + frame_length)
        for a, b in merged
    ]
    return VadResult(mask=mask, threshold=threshold, noise_floor=noise_floor,
                     segments=segments)


def speech_frame_mask(vad: VadResult) -> np.ndarray:
    return vad.mask
