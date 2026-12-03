"""Perceptual bit allocation and deterministic scalar quantisation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .bands import CriticalBand, band_assignment_matrix


MAX_BITS_PER_COMPONENT = 32
FULL_SCALE_INT16 = 32768.0


@dataclass(frozen=True)
class AllocationResult:
    bits: np.ndarray
    component_bits: np.ndarray
    desired_bits: np.ndarray
    desired_component_bits: np.ndarray
    quant_step: np.ndarray
    required_quant_step: np.ndarray
    noise_linear: np.ndarray
    noise_db_spl: np.ndarray
    degraded: np.ndarray
    forced_step_increase: np.ndarray
    discarded: np.ndarray
    frame_bit_budget: int
    frame_bits_total: np.ndarray
    components_per_coefficient: int


def _round_half_away(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    return np.where(values >= 0.0, np.floor(values + 0.5), np.ceil(values - 0.5))


def _theoretical_noise(
    band_energy_normalised: np.ndarray,
    bin_count: np.ndarray,
    components: int,
    component_bits: np.ndarray,
) -> np.ndarray:
    """Noise estimate for the step selected at each component bit depth."""

    safe_count = np.maximum(bin_count, 1)
    component_rms = np.sqrt(
        np.maximum(band_energy_normalised, 0.0) / (safe_count * components)
    )
    denominator = np.power(2.0, component_bits.astype(np.float64)) - 1.0
    quant_step = 2.0 * component_rms / np.maximum(denominator, 1.0)
    noise = components * bin_count * np.minimum(
        quant_step**2 / 12.0, component_rms**2
    )
    noise = np.where(component_bits == 0, band_energy_normalised, noise)
    return np.where(bin_count == 0, 0.0, noise)


def _desired_component_bits(
    band_energy_normalised: np.ndarray,
    bin_count: np.ndarray,
    components: int,
    threshold_normalised: np.ndarray,
) -> np.ndarray:
    """Smallest per-component bit depth whose quantisation noise is masked."""

    desired = np.zeros(band_energy_normalised.shape, dtype=np.int64)
    for band in range(band_energy_normalised.size):
        count = int(bin_count[band])
        energy = float(band_energy_normalised[band])
        if count == 0 or energy <= 0.0 or energy <= threshold_normalised[band]:
            continue
        component_rms = np.sqrt(energy / (count * components))
        found = MAX_BITS_PER_COMPONENT
        for bits in range(1, MAX_BITS_PER_COMPONENT + 1):
            quant_step = 2.0 * component_rms / (2.0**bits - 1.0)
            noise = components * count * min(
                quant_step**2 / 12.0, component_rms**2
            )
            if noise <= threshold_normalised[band]:
                found = bits
                break
        desired[band] = found
    return desired


def _greedy_allocate(
    band_energy_normalised: np.ndarray,
    bin_count: np.ndarray,
    components: int,
    threshold_normalised: np.ndarray,
    desired_component_bits: np.ndarray,
    bit_budget: int,
) -> np.ndarray:
    """Load bits one component-depth at a time under a hard frame budget."""

    band_count = band_energy_normalised.size
    allocated = np.zeros(band_count, dtype=np.int64)
    cost = components * bin_count
    current_noise = _theoretical_noise(
        band_energy_normalised, bin_count, components, allocated
    )
    remaining = int(bit_budget)

    while True:
        best_band = -1
        best_score = -1.0
        best_noise = 0.0
        for band in range(band_count):
            increment_cost = int(cost[band])
            if (
                allocated[band] >= desired_component_bits[band]
                or increment_cost <= 0
                or increment_cost > remaining
            ):
                continue
            next_bits = allocated[band] + 1
            next_noise = float(
                _theoretical_noise(
                    band_energy_normalised[band : band + 1],
                    np.asarray([bin_count[band]], dtype=np.int64),
                    components,
                    np.asarray([next_bits], dtype=np.int64),
                )[0]
            )
            threshold = float(threshold_normalised[band])
            audible_current = max(0.0, float(current_noise[band]) - threshold)
            audible_next = max(0.0, next_noise - threshold)
            headroom_current = max(0.0, min(float(current_noise[band]), threshold))
            headroom_next = max(0.0, min(next_noise, threshold))
            gain = (audible_current - audible_next) + 1e-12 * (
                headroom_current - headroom_next
            )
            score = gain / float(increment_cost)
            if score > best_score:
                best_band = band
                best_score = score
                best_noise = next_noise
        if best_band < 0:
            break
        allocated[best_band] += 1
        remaining -= int(cost[best_band])
        current_noise[best_band] = best_noise

    return allocated


def _quantise_coefficients(
    real: np.ndarray,
    imag: np.ndarray,
    transform_name: str,
    bands: list[CriticalBand],
    component_bits: np.ndarray,
    band_energy_normalised: np.ndarray,
    bin_frequencies_hz: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Quantise each band and return steps, discarded mask and actual noise."""

    frame_count, length = real.shape
    band_count = len(bands)
    steps = np.zeros((frame_count, band_count), dtype=np.float64)
    discarded = np.zeros((frame_count, band_count), dtype=bool)
    assignment = band_assignment_matrix(bin_frequencies_hz, bands)
    q_per_bin = np.ones((frame_count, length), dtype=np.float64)
    discard_per_bin = np.zeros_like(q_per_bin, dtype=bool)
    components = 2 if transform_name == "int_fft_lifting" else 1

    for band in range(band_count):
        indices = np.asarray(bands[band].bin_indices, dtype=np.int64)
        if indices.size == 0:
            continue
        for frame in range(frame_count):
            bits = int(component_bits[frame, band])
            count = indices.size
            energy = float(band_energy_normalised[frame, band])
            component_rms = np.sqrt(
                max(energy, 0.0) / max(count * components, 1)
            )
            if bits == 0:
                steps[frame, band] = 2.0 * component_rms
                discarded[frame, band] = True
                discard_per_bin[frame, indices] = True
                continue
            step = 2.0 * component_rms / max(2.0**bits - 1.0, 1.0)
            step = max(step, np.finfo(np.float64).tiny)
            steps[frame, band] = step
            q_per_bin[frame, indices] = step

    if transform_name == "int_fft_lifting":
        real_q = _round_half_away(real.astype(np.float64) / q_per_bin) * q_per_bin
        imag_q = _round_half_away(imag.astype(np.float64) / q_per_bin) * q_per_bin
        real_q[discard_per_bin] = 0.0
        imag_q[discard_per_bin] = 0.0
        error_power = (real.astype(np.float64) - real_q) ** 2 + (
            imag.astype(np.float64) - imag_q
        ) ** 2
        bins = length // 2 + 1
        error_power = error_power[:, :bins]
        power_denominator = float(length**2) * FULL_SCALE_INT16**2
        scale = np.full(bins, 2.0 / power_denominator, dtype=np.float64)
        scale[0] = 1.0 / power_denominator
        scale[-1] = 1.0 / power_denominator
        bin_noise = error_power * scale[None, :]
    else:
        real_q = _round_half_away(real.astype(np.float64) / q_per_bin) * q_per_bin
        real_q[discard_per_bin] = 0.0
        bin_noise = ((real.astype(np.float64) - real_q) ** 2) / (
            float(length**2) * FULL_SCALE_INT16**2
        )

    noise = bin_noise @ assignment
    return steps, discarded, noise


def allocate_and_quantize(
    real: np.ndarray,
    imag: np.ndarray,
    bin_power: np.ndarray,
    bin_frequencies_hz: np.ndarray,
    bands: list[CriticalBand],
    threshold_linear_spl: np.ndarray,
    transform_name: str,
    target_bitrate_bps: int,
    sample_rate: int,
    full_scale_spl_db: float,
) -> AllocationResult:
    """Allocate bits and measure the resulting quantisation noise.

    The per-frame budget is ``floor(target_bitrate * frame_length / sample_rate)``.
    Every allocation is an integer number of coefficient bits, so the resulting
    total is always less than or equal to that budget.
    """

    real = np.asarray(real, dtype=np.int64)
    imag = np.asarray(imag, dtype=np.int64)
    power = np.asarray(bin_power, dtype=np.float64)
    threshold_linear_spl = np.asarray(threshold_linear_spl, dtype=np.float64)
    components = 2 if transform_name == "int_fft_lifting" else 1
    frame_count, length = real.shape
    band_count = len(bands)
    assignment = band_assignment_matrix(bin_frequencies_hz, bands)
    band_energy = power @ assignment
    spl_scale = float(10.0 ** (full_scale_spl_db / 10.0))
    threshold_normalised = threshold_linear_spl / spl_scale
    bin_count = np.asarray([band.bin_count for band in bands], dtype=np.int64)
    frame_bit_budget = int(np.floor(target_bitrate_bps * length / sample_rate))

    component_bits = np.zeros((frame_count, band_count), dtype=np.int64)
    desired_component_bits = np.zeros_like(component_bits)
    for frame in range(frame_count):
        desired_component_bits[frame] = _desired_component_bits(
            band_energy[frame],
            bin_count,
            components,
            threshold_normalised[frame],
        )
        component_bits[frame] = _greedy_allocate(
            band_energy[frame],
            bin_count,
            components,
            threshold_normalised[frame],
            desired_component_bits[frame],
            frame_bit_budget,
        )

    bits = component_bits * components * bin_count[None, :]
    desired_bits_total = desired_component_bits * components * bin_count[None, :]
    required_steps = np.zeros_like(bits, dtype=np.float64)
    quant_steps = np.zeros_like(bits, dtype=np.float64)
    for frame in range(frame_count):
        for band in range(band_count):
            count = int(bin_count[band])
            if count == 0:
                continue
            energy = max(float(band_energy[frame, band]), 0.0)
            component_rms = np.sqrt(energy / (count * components))
            threshold = max(float(threshold_normalised[frame, band]), 0.0)
            required_steps[frame, band] = np.sqrt(
                12.0 * threshold / max(count * components, 1)
            )
            allocated = int(component_bits[frame, band])
            quant_steps[frame, band] = (
                2.0 * component_rms
                if allocated == 0
                else 2.0 * component_rms / max(2.0**allocated - 1.0, 1.0)
            )

    _, discarded, noise = _quantise_coefficients(
        real,
        imag,
        transform_name,
        bands,
        component_bits,
        band_energy,
        bin_frequencies_hz,
    )
    degraded = component_bits < desired_component_bits
    forced = degraded | (
        (required_steps > 0.0)
        & (quant_steps > required_steps * (1.0 + 1e-12))
    )
    forced &= (~discarded) | (desired_component_bits > 0)
    noise_spl = noise * spl_scale
    noise_db_spl = 10.0 * np.log10(np.maximum(noise_spl, 10.0**(-300.0 / 10.0)))
    frame_bits_total = bits.sum(axis=1)

    return AllocationResult(
        bits=bits,
        component_bits=component_bits,
        desired_bits=desired_bits_total,
        desired_component_bits=desired_component_bits,
        quant_step=quant_steps,
        required_quant_step=required_steps,
        noise_linear=noise,
        noise_db_spl=noise_db_spl,
        degraded=degraded,
        forced_step_increase=forced,
        discarded=discarded,
        frame_bit_budget=frame_bit_budget,
        frame_bits_total=frame_bits_total,
        components_per_coefficient=components,
    )

