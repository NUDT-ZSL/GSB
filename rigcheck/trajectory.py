"""Temporal smoothing, gap interpolation and per-frame residual statistics.

Missing marker samples are first reconstructed by linear interpolation between
the nearest observed neighbours (held at the boundaries).  The filled track is
then smoothed with a centered triangular window (edge frames use the available
samples with renormalised weights).  Residuals are ``raw - smoothed`` on observed
samples only and feed both the jitter flags and the segment diagnosis.

The module also provides :class:`StreamingTrajectorySmoother`, a delayed-commit
ledger: a frame's residual is frozen once its centered window is complete, so a
later window-length change can only affect not-yet-committed frames.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .errors import MarkerFrameError


def triangular_kernel(window: int) -> tuple[int, np.ndarray]:
    effective = max(3, int(window))
    if effective % 2 == 0:
        effective += 1
    half = effective // 2
    offsets = np.arange(-half, half + 1, dtype=np.int64)
    weights = (half + 1 - np.abs(offsets)).astype(np.float64)
    return effective, weights / weights.sum()


def interpolate_missing(positions: np.ndarray, observed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Linear-interpolate missing entries per marker/coordinate.

    Returns the filled array and an ``interpolated`` mask (True where the raw
    sample was missing and has been reconstructed).
    """
    frame_count, marker_count, coordinates = positions.shape
    filled = positions.copy()
    interpolated = ~observed
    for marker in range(marker_count):
        obs_frames = np.flatnonzero(observed[:, marker])
        if obs_frames.size == 0:
            raise MarkerFrameError(
                f"Marker {marker} has no observed frames at all; cannot reconstruct trajectory.",
                details={"marker_index": int(marker)})
        for coord in range(coordinates):
            series = filled[:, marker, coord]
            known_values = positions[obs_frames, marker, coord]
            all_frames = np.arange(frame_count)
            series[:] = np.interp(all_frames, obs_frames, known_values)
            filled[:, marker, coord] = series
    return filled, interpolated


def smooth_filled(filled: np.ndarray, window: int) -> tuple[np.ndarray, int]:
    """Centered triangular weighted moving average with edge truncation."""
    frame_count = filled.shape[0]
    effective_window, kernel = triangular_kernel(window)
    half = effective_window // 2
    smoothed = np.zeros_like(filled)
    weight_sum = np.zeros(frame_count, dtype=np.float64)
    for kernel_position, weight in enumerate(kernel):
        offset = kernel_position - half
        # smoothed[f] += weight * filled[f + offset], with out-of-range frames
        # dropped and the remaining weights renormalised per frame.
        if offset >= 0:
            target_start, target_end = 0, frame_count - offset
            source_start, source_end = offset, frame_count
        else:
            target_start, target_end = -offset, frame_count
            source_start, source_end = 0, frame_count + offset
        if target_end <= target_start or source_end <= source_start:
            continue
        smoothed[target_start:target_end] += weight * filled[source_start:source_end]
        weight_sum[target_start:target_end] += weight
    smoothed /= np.maximum(weight_sum[:, None, None], 1e-12)
    return smoothed, effective_window


def smooth_local_polynomial(filled: np.ndarray, window: int, degree: int = 2) -> tuple[np.ndarray, int]:
    """Windowed local polynomial (Savitzky-Golay style) smoothing.

    A degree-``degree`` polynomial is least-squares fitted to the samples in a
    per-frame time window and evaluated at the target frame.  Compared with a
    moving average it preserves smooth fast motion (the swing choreography)
    while still suppressing measurement noise.  Edge frames use the nearest
    full window with the evaluation position adjusted.
    """
    frame_count = filled.shape[0]
    effective_window = max(3, int(window))
    if effective_window % 2 == 0:
        effective_window += 1
    effective_window = min(effective_window, frame_count)
    degree = min(int(degree), effective_window - 1)
    half = effective_window // 2
    smoothed = np.zeros_like(filled)
    for frame in range(frame_count):
        start = max(0, min(frame - half, frame_count - effective_window))
        end = start + effective_window
        local_x = np.arange(effective_window, dtype=np.float64)
        evaluate_x = float(frame - start)
        vandermonde = np.vander(local_x, degree + 1, increasing=True)
        pseudoinverse = np.linalg.pinv(vandermonde)
        evaluation_vector = np.array([evaluate_x ** power for power in range(degree + 1)])
        coefficients = evaluation_vector @ pseudoinverse  # (W,) mapping samples -> fitted value
        smoothed[frame] = np.tensordot(coefficients, filled[start:end], axes=(0, 0))
    return smoothed, effective_window


@dataclass
class TrajectoryResult:
    segment_id: str
    frame_count: int
    marker_ids: list[str]
    window: int
    raw: np.ndarray                 # (F, M, 3)
    observed: np.ndarray            # (F, M) bool
    filled: np.ndarray              # (F, M, 3) interpolated + held
    interpolated: np.ndarray        # (F, M) bool
    smoothed: np.ndarray            # (F, M, 3)
    residual: np.ndarray             # (F, M, 3) raw-smoothed (0 where missing)
    residual_norm: np.ndarray       # (F, M)
    frame_residual_rms: np.ndarray  # (F,)
    frame_residual_max: np.ndarray  # (F,)
    jitter_flag: np.ndarray         # (F,) bool
    jitter_score: np.ndarray        # (F,)
    missing_marker_count: np.ndarray  # (F,)
    interpolated_marker_count: np.ndarray  # (F,)
    stats: dict[str, Any] = field(default_factory=dict)

    def to_frame_records(self) -> list[dict[str, Any]]:
        records = []
        for frame in range(self.frame_count):
            records.append({
                "frame": frame,
                "residual_rms_m": float(self.frame_residual_rms[frame]),
                "residual_max_m": float(self.frame_residual_max[frame]),
                "jitter_flag": bool(self.jitter_flag[frame]),
                "jitter_score_m": float(self.jitter_score[frame]),
                "missing_marker_count": int(self.missing_marker_count[frame]),
                "interpolated_marker_count": int(self.interpolated_marker_count[frame]),
            })
        return records


def smooth_trajectory(
    segment_id: str,
    raw_positions: np.ndarray,
    observed: np.ndarray,
    marker_ids: list[str],
    window: int = 7,
    jitter_residual_m: float = 0.012,
    method: str = "local_quadratic",
) -> TrajectoryResult:
    raw = np.asarray(raw_positions, dtype=np.float64)
    observed = np.asarray(observed, dtype=bool)
    if raw.shape[:2] != observed.shape:
        raise MarkerFrameError("positions/observed shape mismatch in smoothing.")
    filled, interpolated = interpolate_missing(raw, observed)
    if method == "triangular":
        smoothed, effective_window = smooth_filled(filled, window)
    elif method == "local_quadratic":
        smoothed, effective_window = smooth_local_polynomial(filled, window, degree=2)
    else:
        raise MarkerFrameError(f"Unknown smoothing method {method!r}.")

    residual = np.zeros_like(raw)
    residual[observed] = raw[observed] - smoothed[observed]
    residual_norm = np.linalg.norm(residual, axis=2)
    residual_norm[~observed] = 0.0

    observed_counts = np.maximum(observed.sum(axis=1), 1)
    frame_residual_rms = np.sqrt((residual_norm ** 2).sum(axis=1) / observed_counts)
    frame_residual_max = residual_norm.max(axis=1)
    jitter_score = frame_residual_max.copy()
    jitter_flag = jitter_score > jitter_residual_m

    all_observed_norms = residual_norm[observed]
    stats = {
        "window_frames": effective_window,
        "method": method,
        "jitter_residual_threshold_m": jitter_residual_m,
        "observed_marker_samples": int(observed.sum()),
        "missing_marker_samples": int((~observed).sum()),
        "residual_rms_m": float(np.sqrt(np.mean(residual[observed] ** 2))) if observed.any() else 0.0,
        "residual_p95_m": float(np.percentile(all_observed_norms, 95)) if all_observed_norms.size else 0.0,
        "residual_max_m": float(all_observed_norms.max()) if all_observed_norms.size else 0.0,
        "jitter_frame_count": int(jitter_flag.sum()),
        "jitter_frames": [int(f) for f in np.flatnonzero(jitter_flag)],
        "max_frame_residual_rms_m": float(frame_residual_rms.max()),
    }
    return TrajectoryResult(
        segment_id=segment_id, frame_count=raw.shape[0], marker_ids=list(marker_ids),
        window=effective_window, raw=raw, observed=observed, filled=filled,
        interpolated=interpolated, smoothed=smoothed, residual=residual,
        residual_norm=residual_norm, frame_residual_rms=frame_residual_rms,
        frame_residual_max=frame_residual_max, jitter_flag=jitter_flag,
        jitter_score=jitter_score, missing_marker_count=(~observed).sum(axis=1).astype(np.int64),
        interpolated_marker_count=interpolated.sum(axis=1).astype(np.int64),
        stats=stats,
    )


def reconstruction_stats(smoothed: np.ndarray, clean_positions: np.ndarray,
                           observed: np.ndarray) -> dict[str, Any]:
    """Compare reconstructed/smoothed track against the clean reference track."""
    clean = np.asarray(clean_positions, dtype=np.float64)
    error = np.linalg.norm(smoothed - clean, axis=2)  # (F, M)
    missing_mask = ~np.asarray(observed, dtype=bool)
    missing_errors = error[missing_mask]
    all_errors = error.reshape(-1)
    return {
        "all_frames_rmse_m": float(np.sqrt(np.mean(error ** 2))),
        "all_frames_max_m": float(error.max()),
        "missing_frames_rmse_m": float(np.sqrt(np.mean(missing_errors ** 2))) if missing_errors.size else 0.0,
        "missing_frames_max_m": float(missing_errors.max()) if missing_errors.size else 0.0,
        "missing_samples": int(missing_errors.size),
    }


@dataclass(frozen=True)
class CommittedFrame:
    frame: int
    window: int
    smoothed: np.ndarray
    residual_norm: np.ndarray
    commit_hash: str


class StreamingTrajectorySmoother:
    """Delayed-commit centered smoother with immutable per-frame residuals.

    Frames are pushed in order.  A frame ``f`` becomes committable once frame
    ``f + half(window)`` has been seen; its smoothed value uses the same
    triangular edge-truncated rule as :func:`smooth_trajectory`.  Committed
    frames are frozen: calling :meth:`set_window` only changes the support used
    by frames committed afterwards.
    """

    def __init__(self, marker_count: int, window: int = 7,
                 jitter_residual_m: float = 0.012) -> None:
        self.marker_count = marker_count
        self.window = max(3, int(window))
        if self.window % 2 == 0:
            self.window += 1
        self.jitter_residual_m = jitter_residual_m
        self._buffer: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        self._next_frame = 0
        self.committed: dict[int, CommittedFrame] = {}

    def set_window(self, window: int) -> None:
        """Change the window for future commits; committed residuals stay fixed."""
        effective = max(3, int(window))
        if effective % 2 == 0:
            effective += 1
        self.window = effective

    def push(self, frame: int, positions: np.ndarray, observed: np.ndarray) -> None:
        self._buffer[int(frame)] = (
            np.asarray(positions, dtype=np.float64).copy(),
            np.asarray(observed, dtype=bool).copy(),
        )
        self._next_frame = max(self._next_frame, int(frame) + 1)
        self.commit_due()

    def _compute_frame(self, frame: int) -> CommittedFrame:
        half = self.window // 2
        effective_window, kernel = triangular_kernel(self.window)
        smoothed = np.zeros((self.marker_count, 3), dtype=np.float64)
        weight_sum = 0.0
        for kernel_position, weight in enumerate(kernel):
            offset = kernel_position - half
            source_frame = frame + offset
            if source_frame not in self._buffer:
                continue
            positions, _ = self._buffer[source_frame]
            smoothed += weight * positions
            weight_sum += weight
        smoothed /= max(weight_sum, 1e-12)
        raw, observed = self._buffer[frame]
        residual = np.zeros((self.marker_count, 3), dtype=np.float64)
        residual[observed] = raw[observed] - smoothed[observed]
        residual_norm = np.linalg.norm(residual, axis=1)
        residual_norm[~observed] = 0.0
        digest = hashlib.sha256(
            f"{frame}|{effective_window}|{raw.tobytes()}|{observed.tobytes()}".encode()
        ).hexdigest()[:16]
        return CommittedFrame(frame=frame, window=effective_window, smoothed=smoothed,
                              residual_norm=residual_norm, commit_hash=digest)

    def commit_due(self) -> list[int]:
        half = self.window // 2
        committed_now: list[int] = []
        latest = self._next_frame - 1
        due_up_to = latest - half
        for frame in range(0, due_up_to + 1):
            if frame in self.committed or frame not in self._buffer:
                continue
            self.committed[frame] = self._compute_frame(frame)
            committed_now.append(frame)
        return committed_now

    def flush(self) -> dict[int, CommittedFrame]:
        for frame in sorted(self._buffer):
            if frame not in self.committed:
                self.committed[frame] = self._compute_frame(frame)
        return dict(sorted(self.committed.items()))

    def residual_snapshot(self) -> dict[int, np.ndarray]:
        return {frame: commit.residual_norm.copy() for frame, commit in self.committed.items()}
