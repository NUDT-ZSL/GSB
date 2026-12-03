"""Critical-band definitions and frequency helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np


# Zwicker-style Bark edges.  The final edge is replaced by Nyquist for the
# active sample rate.  Bands that contain no transform bin are retained and
# explicitly marked as empty so the partitioning remains comparable.
DEFAULT_BARK_EDGES_HZ: tuple[float, ...] = (
    0.0,
    100.0,
    200.0,
    300.0,
    400.0,
    510.0,
    630.0,
    770.0,
    920.0,
    1080.0,
    1270.0,
    1480.0,
    1720.0,
    2000.0,
    2320.0,
    2700.0,
    3150.0,
    3700.0,
    4400.0,
    5300.0,
    6400.0,
    7700.0,
    9500.0,
    12000.0,
    15500.0,
)


@dataclass(frozen=True)
class CriticalBand:
    index: int
    label: str
    low_hz: float
    high_hz: float
    center_hz: float
    bin_indices: tuple[int, ...]

    @property
    def bin_count(self) -> int:
        return len(self.bin_indices)

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "label": self.label,
            "low_hz": self.low_hz,
            "high_hz": self.high_hz,
            "center_hz": self.center_hz,
            "bin_count": self.bin_count,
            "bin_indices": list(self.bin_indices),
        }


def bark(frequency_hz: np.ndarray | float) -> np.ndarray:
    """Traunmueller Bark-like frequency scale.

    The exact scale is a model parameter in spirit, but this compact closed
    form is deterministic and monotonic over the audio band.
    """

    f = np.maximum(np.asarray(frequency_hz, dtype=np.float64), 1.0)
    return 6.0 * np.arcsinh(f / 600.0)


def active_band_edges(sample_rate: int) -> list[float]:
    """Return Bark edges clipped/extended to Nyquist."""

    nyquist = sample_rate / 2.0
    edges = [edge for edge in DEFAULT_BARK_EDGES_HZ if edge < nyquist]
    if not edges:
        edges = [0.0]
    if edges[0] != 0.0:
        edges.insert(0, 0.0)
    if edges[-1] < nyquist:
        edges.append(float(nyquist))
    else:
        edges[-1] = float(nyquist)
    return edges


def build_critical_bands(
    sample_rate: int, bin_frequencies_hz: Iterable[float]
) -> list[CriticalBand]:
    """Assign transform bins to nominal critical bands.

    The upper edge is inclusive only for the final band, ensuring Nyquist is
    represented once.  Empty nominal bands are preserved in the partition.
    """

    frequencies = np.asarray(list(bin_frequencies_hz), dtype=np.float64)
    edges = active_band_edges(sample_rate)
    bands: list[CriticalBand] = []
    for index, (low, high) in enumerate(zip(edges[:-1], edges[1:])):
        if index == len(edges) - 2:
            selected = (frequencies >= low) & (frequencies <= high)
        else:
            selected = (frequencies >= low) & (frequencies < high)
        bin_indices = tuple(int(i) for i in np.flatnonzero(selected))
        center = 0.5 * (low + high)
        if low == 0.0:
            center = max(50.0, min(high, 50.0))
        bands.append(
            CriticalBand(
                index=index,
                label=f"CB{index:02d}_{int(round(low))}_{int(round(high))}Hz",
                low_hz=float(low),
                high_hz=float(high),
                center_hz=float(center),
                bin_indices=bin_indices,
            )
        )
    return bands


def band_assignment_matrix(
    bin_frequencies_hz: Iterable[float], bands: list[CriticalBand]
) -> np.ndarray:
    """One-hot bin-to-critical-band matrix with shape ``(bins, bands)``."""

    frequencies = np.asarray(list(bin_frequencies_hz), dtype=np.float64)
    matrix = np.zeros((frequencies.size, len(bands)), dtype=np.float64)
    for band in bands:
        matrix[list(band.bin_indices), band.index] = 1.0
    return matrix


def band_for_frequency(frequency_hz: float, bands: list[CriticalBand]) -> CriticalBand:
    """Find the nominal critical band containing a frequency."""

    for band in bands:
        if band.low_hz <= frequency_hz <= band.high_hz:
            return band
    raise ValueError(f"frequency {frequency_hz} is outside the critical-band range")

