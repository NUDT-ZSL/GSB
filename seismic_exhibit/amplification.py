from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .models import Project, Site, Source

_SURFACE_EPS = 1e-9


@dataclass(frozen=True)
class PathLayer:
    layer_id: str
    from_depth: float
    to_depth: float
    thickness: float
    vs: float
    density: float
    damping: float
    impedance: float
    direction: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "from_depth": self.from_depth,
            "to_depth": self.to_depth,
            "thickness": self.thickness,
            "vs": self.vs,
            "density": self.density,
            "damping": self.damping,
            "impedance": self.impedance,
            "direction": self.direction,
        }


@dataclass
class AmplificationResult:
    frequencies: np.ndarray
    transfer_magnitude: np.ndarray
    transfer_phase_rad: np.ndarray
    cumulative_amplification: float
    free_surface_factor: float
    frequency_peak: dict[str, float]
    dominant_frequency_hz: float
    transfer_at_dominant: dict[str, float]
    path_layers: tuple[PathLayer, ...]
    transmission_terms: tuple[dict[str, Any], ...]
    source_excitation_scale: float
    source_scale: float
    first_arrival: float
    time: np.ndarray
    base_acceleration: np.ndarray
    first_active_index: int | None
    recomputed_from_index: int
    amplitude_peak: dict[str, Any] | None
    base_input_before_arrival_max_abs: float


def _vertical_path(site: Site, source_depth: float, foundation_depth: float) -> tuple[PathLayer, ...]:
    if abs(source_depth - foundation_depth) <= 1e-10:
        layer = site.layer_at_depth(source_depth)
        return ()
    low = min(source_depth, foundation_depth)
    high = max(source_depth, foundation_depth)
    direction = "downward" if foundation_depth > source_depth else "upward"
    layers: list[PathLayer] = []
    for layer in site.layers:
        top = max(low, layer.top_depth)
        bottom = min(high, layer.bottom_depth)
        if bottom - top <= 1e-12:
            continue
        layers.append(
            PathLayer(
                layer_id=layer.id,
                from_depth=float(top),
                to_depth=float(bottom),
                thickness=float(bottom - top),
                vs=float(layer.vs),
                density=float(layer.density),
                damping=float(layer.damping),
                impedance=float(layer.impedance),
                direction=direction,
            )
        )
    if foundation_depth < source_depth:
        layers.reverse()
    return tuple(layers)


def _transfer_curve(
    path_layers: tuple[PathLayer, ...],
    frequencies: np.ndarray,
    free_surface_factor: float,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    omega = 2.0 * np.pi * frequencies
    transfer = np.full(frequencies.shape, free_surface_factor, dtype=complex)
    terms: list[dict[str, Any]] = []
    for index, layer in enumerate(path_layers):
        propagation = np.exp(
            -1j * omega * layer.thickness / layer.vs
            - omega * layer.damping * layer.thickness / layer.vs
        )
        transfer *= propagation
        if index + 1 < len(path_layers):
            next_layer = path_layers[index + 1]
            transmission = 2.0 * layer.impedance / (layer.impedance + next_layer.impedance)
            transfer *= transmission
            terms.append(
                {
                    "from_layer": layer.layer_id,
                    "to_layer": next_layer.layer_id,
                    "impedance_from": layer.impedance,
                    "impedance_to": next_layer.impedance,
                    "transmission_coefficient": float(transmission),
                    "impedance_ratio": float(next_layer.impedance / layer.impedance),
                }
            )
    if not path_layers:
        transfer = np.full(frequencies.shape, free_surface_factor, dtype=complex)
    return transfer, terms


def _source_scale(source: Source) -> float:
    return float(source.amplitude * (10.0 ** (0.5 * (source.magnitude - 6.0))))


def source_pulse(relative_time: np.ndarray, source: Source) -> np.ndarray:
    """Causal deterministic acceleration pulse, zero for negative relative time."""
    relative = np.asarray(relative_time, dtype=float)
    result = np.zeros_like(relative)
    active = relative >= 0.0
    if not np.any(active):
        return result
    tau = relative[active]
    envelope = (1.0 - np.exp(-tau / source.rise_time)) * np.exp(-tau / source.decay_time)
    oscillation = np.sin(2.0 * np.pi * source.dominant_frequency_hz * tau)
    result[active] = envelope * oscillation
    result[relative == 0.0] = 0.0
    return result


def _base_motion(
    time: np.ndarray,
    source: Source,
    first_arrival: float,
    scale: float,
) -> tuple[np.ndarray, int | None, dict[str, Any] | None, float]:
    base = np.zeros_like(time)
    relative = time - first_arrival
    active = relative >= 0.0
    if not np.any(active):
        return base, None, None, 0.0
    base[active] = scale * source_pulse(relative[active], source)
    first_active_index = int(np.flatnonzero(active)[0])
    before = base[:first_active_index]
    before_max = float(np.max(np.abs(before))) if before.size else 0.0
    peak_index = int(np.argmax(np.abs(base)))
    peak = {
        "value": float(base[peak_index]),
        "abs_value": float(abs(base[peak_index])),
        "time": float(time[peak_index]),
        "sample_index": peak_index,
    }
    return base, first_active_index, peak, before_max


def compute_amplification(
    project: Project,
    base_arrival: float,
    time: np.ndarray,
    previous: AmplificationResult | None = None,
) -> AmplificationResult:
    path_layers = _vertical_path(
        project.site,
        project.source.depth,
        project.building.foundation.depth,
    )
    free_surface_factor = 2.0 if project.building.foundation.depth <= _SURFACE_EPS else 1.0
    max_frequency = max(20.0, 4.0 * project.source.dominant_frequency_hz)
    frequencies = np.linspace(0.05, max_frequency, 512)
    transfer, transmission_terms = _transfer_curve(path_layers, frequencies, free_surface_factor)
    magnitude = np.abs(transfer)
    phase = np.unwrap(np.angle(transfer))
    dominant = float(project.source.dominant_frequency_hz)
    dominant_complex = complex(
        float(np.interp(dominant, frequencies, transfer.real)),
        float(np.interp(dominant, frequencies, transfer.imag)),
    )
    cumulative = float(abs(dominant_complex))
    peak_frequency_index = int(np.argmax(magnitude))

    frequency_peak = {
        "frequency_hz": float(frequencies[peak_frequency_index]),
        "magnitude": float(magnitude[peak_frequency_index]),
    }
    transfer_at_dominant = {
        "frequency_hz": dominant,
        "real": float(dominant_complex.real),
        "imag": float(dominant_complex.imag),
        "magnitude": cumulative,
        "phase_rad": float(np.angle(dominant_complex)),
    }
    excitation_scale = _source_scale(project.source)
    scale = excitation_scale * cumulative
    if previous is None:
        base, first_active_index, amplitude_peak, before_max = _base_motion(
            time,
            project.source,
            base_arrival,
            scale,
        )
        recomputed_from_index = 0
    else:
        base, first_active_index, amplitude_peak, recomputed_from_index = rebuild_base_motion_suffix(
            project,
            previous,
            cumulative,
            base_arrival,
            time,
        )
        before_max = (
            float(np.max(np.abs(base[:recomputed_from_index])))
            if recomputed_from_index > 0
            else 0.0
        )
    return AmplificationResult(
        frequencies=frequencies,
        transfer_magnitude=magnitude,
        transfer_phase_rad=phase,
        cumulative_amplification=cumulative,
        free_surface_factor=free_surface_factor,
        frequency_peak=frequency_peak,
        dominant_frequency_hz=dominant,
        transfer_at_dominant=transfer_at_dominant,
        path_layers=path_layers,
        transmission_terms=tuple(transmission_terms),
        source_excitation_scale=excitation_scale,
        source_scale=scale,
        first_arrival=float(base_arrival),
        time=time,
        base_acceleration=base,
        first_active_index=first_active_index,
        recomputed_from_index=int(recomputed_from_index),
        amplitude_peak=amplitude_peak,
        base_input_before_arrival_max_abs=before_max,
    )


def rebuild_base_motion_suffix(
    project: Project,
    old: AmplificationResult,
    new_cumulative: float,
    new_arrival: float,
    time: np.ndarray,
) -> tuple[np.ndarray, int | None, dict[str, Any] | None, int]:
    """Reuse the provably zero prefix and recompute only the active suffix."""
    new_scale = _source_scale(project.source) * new_cumulative
    new_pulse = source_pulse(time - new_arrival, project.source)
    new_active = time >= new_arrival
    old_first = old.first_active_index
    new_first = int(np.flatnonzero(new_active)[0]) if np.any(new_active) else None
    if old_first is None and new_first is None:
        start = len(time)
    elif old_first is None:
        start = int(new_first)  # type: ignore[arg-type]
    elif new_first is None:
        start = int(old_first)
    else:
        start = min(int(old_first), int(new_first))
    base = old.base_acceleration.copy()
    base[start:] = 0.0
    if new_first is not None:
        base[new_first:] = new_scale * new_pulse[new_first:]
    before = base[:start]
    if before.size and np.any(before != 0.0):
        # This should never happen with a causal wavelet; fall back to a full
        # deterministic recomputation instead of carrying contaminated state.
        base, first_active_index, amplitude_peak, _ = _base_motion(
            time,
            project.source,
            new_arrival,
            new_scale,
        )
        return base, first_active_index, amplitude_peak, 0
    if new_first is None or not np.any(base):
        return base, None, None, start
    peak_index = int(np.argmax(np.abs(base)))
    amplitude_peak = {
        "value": float(base[peak_index]),
        "abs_value": float(abs(base[peak_index])),
        "time": float(time[peak_index]),
        "sample_index": peak_index,
    }
    return base, new_first, amplitude_peak, start
