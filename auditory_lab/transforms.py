"""Deterministic reversible integer transforms.

Two front-ends are provided:

* ``int_fft_lifting``: radix-2 FFT whose complex twiddle rotations are
  implemented as three reversible lifting shears with Q16 dyadic
  coefficients.  Every rounding point is explicit and deterministic.
* ``int_wht_sequency``: an unnormalised Walsh-Hadamard transform, sorted by
  sequency.  It uses integer adds/subtracts only.

Both transforms reconstruct int16 input samples exactly.  Their coefficient
power is expressed in full-scale-normalised units and their scaling/truncation
metadata is returned with every spectrum.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

TWIDDLE_FRACTION_BITS = 16
_TWIDDLE_ONE = 1 << TWIDDLE_FRACTION_BITS
_TWIDDLE_HALF = 1 << (TWIDDLE_FRACTION_BITS - 1)
_FULL_SCALE_INT16 = 32768.0


@dataclass(frozen=True)
class TransformMetadata:
    name: str
    coefficient_scale: str
    integer_reversible: bool
    fixed_point_fraction_bits: int
    rounding: str
    truncation_positions: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "coefficient_scale": self.coefficient_scale,
            "integer_reversible": self.integer_reversible,
            "fixed_point_fraction_bits": self.fixed_point_fraction_bits,
            "rounding": self.rounding,
            "truncation_positions": list(self.truncation_positions),
        }


TRANSFORMS: dict[str, TransformMetadata] = {
    "int_fft_lifting": TransformMetadata(
        name="int_fft_lifting",
        coefficient_scale=(
            "int64 unnormalised radix-2 DFT; one-sided bin power uses "
            "2*|X[k]|^2/(N^2*32768^2) (DC/Nyquist use the single weight)"
        ),
        integer_reversible=True,
        fixed_point_fraction_bits=TWIDDLE_FRACTION_BITS,
        rounding="round-half-away-from-zero",
        truncation_positions=(
            "twiddle_shear_1",
            "twiddle_shear_2",
            "twiddle_shear_3",
        ),
    ),
    "int_wht_sequency": TransformMetadata(
        name="int_wht_sequency",
        coefficient_scale=(
            "int64 unnormalised Hadamard H_N; one-sided sequency-bin power is "
            "Y[k]^2/(N^2*32768^2)"
        ),
        integer_reversible=True,
        fixed_point_fraction_bits=0,
        rounding="integer add/subtract only (no truncation)",
        truncation_positions=(),
    ),
}


def transform_names() -> tuple[str, ...]:
    return tuple(TRANSFORMS)


def get_transform_metadata(name: str) -> TransformMetadata:
    try:
        return TRANSFORMS[name]
    except KeyError as exc:
        raise ValueError(
            f"unsupported transform {name!r}; choose one of {sorted(TRANSFORMS)}"
        ) from exc


def _mul_round_q16(values: np.ndarray, numerator: np.ndarray) -> np.ndarray:
    """Multiply an int64 array by Q16 rationals and round half away from zero."""

    products = values.astype(np.int64, copy=False) * numerator.astype(
        np.int64, copy=False
    )
    positive = products >= 0
    rounded = np.empty_like(products)
    rounded[positive] = (products[positive] + _TWIDDLE_HALF) >> TWIDDLE_FRACTION_BITS
    rounded[~positive] = -(
        ((-products[~positive]) + _TWIDDLE_HALF) >> TWIDDLE_FRACTION_BITS
    )
    return rounded


def _rotation_shears(
    real: np.ndarray, imag: np.ndarray, shear_a: np.ndarray, shear_b: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Forward complex rotation with three reversible lifting shears."""

    x1 = real + _mul_round_q16(imag, shear_a)
    y1 = imag + _mul_round_q16(x1, shear_b)
    x2 = x1 + _mul_round_q16(y1, shear_a)
    return x2, y1


def _inverse_rotation_shears(
    real: np.ndarray, imag: np.ndarray, shear_a: np.ndarray, shear_b: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Exact inverse of :func:`_rotation_shears`."""

    x1 = real - _mul_round_q16(imag, shear_a)
    y = imag - _mul_round_q16(x1, shear_b)
    x = x1 - _mul_round_q16(y, shear_a)
    return x, y


@lru_cache(maxsize=None)
def _bit_reversal_indices(length: int) -> np.ndarray:
    indices = np.arange(length, dtype=np.int64)
    bits = int(np.log2(length))
    reversed_bits = np.zeros(length, dtype=np.int64)
    for bit in range(bits):
        reversed_bits = (reversed_bits << 1) | ((indices >> bit) & 1)
    return reversed_bits


@lru_cache(maxsize=None)
def _fft_shears(length: int) -> tuple[tuple[np.ndarray, np.ndarray], ...]:
    stages: list[tuple[np.ndarray, np.ndarray]] = []
    size = 2
    while size <= length:
        half = size // 2
        angles = -2.0 * np.pi * np.arange(half, dtype=np.float64) / size
        shear_a = np.rint(-np.tan(angles / 2.0) * _TWIDDLE_ONE).astype(np.int64)
        shear_b = np.rint(np.sin(angles) * _TWIDDLE_ONE).astype(np.int64)
        stages.append((shear_a, shear_b))
        size *= 2
    return tuple(stages)


def _validate_length(length: int) -> None:
    if length <= 0 or length & (length - 1):
        raise ValueError(f"frame length must be a positive power of two, got {length}")


def forward_transform(
    frame: np.ndarray, transform_name: str
) -> tuple[np.ndarray, np.ndarray]:
    """Return integer real/imaginary coefficients for one frame."""

    get_transform_metadata(transform_name)
    samples = np.asarray(frame, dtype=np.int64)
    if samples.ndim != 1:
        raise ValueError("a frame must be one-dimensional")
    length = samples.size
    _validate_length(length)
    if transform_name == "int_wht_sequency":
        real = _forward_wht(samples)
        return real, np.zeros_like(real)
    return _forward_fft(samples)


def inverse_transform(
    real: np.ndarray, imag: np.ndarray, transform_name: str
) -> np.ndarray:
    """Invert integer real/imaginary coefficients exactly."""

    get_transform_metadata(transform_name)
    real = np.asarray(real, dtype=np.int64)
    imag = np.asarray(imag, dtype=np.int64)
    if real.ndim != 1 or imag.shape != real.shape:
        raise ValueError("real and imaginary coefficient arrays must be 1-D and equal")
    length = real.size
    _validate_length(length)
    if transform_name == "int_wht_sequency":
        if np.any(imag):
            raise ValueError("integer WHT coefficients must have zero imaginary part")
        return _inverse_wht(real)
    return _inverse_fft(real, imag)


def _forward_fft(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    length = samples.size
    real = samples[_bit_reversal_indices(length)].copy()
    imag = np.zeros(length, dtype=np.int64)
    for stage_index, (shear_a, shear_b) in enumerate(_fft_shears(length), start=1):
        size = 1 << stage_index
        half = size // 2
        real_blocks = real.reshape(-1, size)
        imag_blocks = imag.reshape(-1, size)
        upper_real = real_blocks[:, :half].copy()
        upper_imag = imag_blocks[:, :half].copy()
        lower_real = real_blocks[:, half:].copy()
        lower_imag = imag_blocks[:, half:].copy()
        twiddled_real, twiddled_imag = _rotation_shears(
            lower_real, lower_imag, shear_a, shear_b
        )
        real_blocks[:, :half] = upper_real + twiddled_real
        imag_blocks[:, :half] = upper_imag + twiddled_imag
        real_blocks[:, half:] = upper_real - twiddled_real
        imag_blocks[:, half:] = upper_imag - twiddled_imag
    return real, imag


def _inverse_fft(real: np.ndarray, imag: np.ndarray) -> np.ndarray:
    length = real.size
    real_work = real.copy()
    imag_work = imag.copy()
    for stage_index in range(int(np.log2(length)), 0, -1):
        size = 1 << stage_index
        half = size // 2
        shear_a, shear_b = _fft_shears(length)[stage_index - 1]
        real_blocks = real_work.reshape(-1, size)
        imag_blocks = imag_work.reshape(-1, size)
        upper_real = real_blocks[:, :half].copy()
        upper_imag = imag_blocks[:, :half].copy()
        lower_real = real_blocks[:, half:].copy()
        lower_imag = imag_blocks[:, half:].copy()
        mean_real = (upper_real + lower_real) // 2
        mean_imag = (upper_imag + lower_imag) // 2
        diff_real = (upper_real - lower_real) // 2
        diff_imag = (upper_imag - lower_imag) // 2
        restored_real, restored_imag = _inverse_rotation_shears(
            diff_real, diff_imag, shear_a, shear_b
        )
        real_blocks[:, :half] = mean_real
        imag_blocks[:, :half] = mean_imag
        real_blocks[:, half:] = restored_real
        imag_blocks[:, half:] = restored_imag
    return real_work[_bit_reversal_indices(length)]


@lru_cache(maxsize=None)
def _wht_sequency_order(length: int) -> np.ndarray:
    """Return row order sorted by sign crossings, then natural row index."""

    signs = np.ones((1, 1), dtype=np.int8)
    while signs.shape[0] < length:
        signs = np.block([[signs, signs], [signs, -signs]])
    crossings = np.sum(signs[:, :-1] * signs[:, 1:] < 0, axis=1)
    crossings = crossings + (signs[:, 0] < 0)
    return np.lexsort((np.arange(length), crossings))


def _forward_wht(samples: np.ndarray) -> np.ndarray:
    length = samples.size
    values = samples.astype(np.int64, copy=True)
    half = 1
    while half < length:
        blocks = values.reshape(-1, half * 2)
        upper = blocks[:, :half].copy()
        lower = blocks[:, half:].copy()
        blocks[:, :half] = upper + lower
        blocks[:, half:] = upper - lower
        half *= 2
    return values[_wht_sequency_order(length)]


def _inverse_wht(coefficients: np.ndarray) -> np.ndarray:
    length = coefficients.size
    values = np.empty(length, dtype=np.int64)
    values[_wht_sequency_order(length)] = coefficients
    half = length // 2
    while half >= 1:
        blocks = values.reshape(-1, half * 2)
        upper = blocks[:, :half].copy()
        lower = blocks[:, half:].copy()
        blocks[:, :half] = (upper + lower) // 2
        blocks[:, half:] = (upper - lower) // 2
        half //= 2
    return values


def one_sided_power(
    real: np.ndarray,
    imag: np.ndarray,
    transform_name: str,
    sample_rate: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Return normalised one-sided bin power and bin frequencies.

    One frame or a batch of frames with shape ``(frames, length)`` is accepted.
    """

    get_transform_metadata(transform_name)
    real = np.asarray(real, dtype=np.float64)
    imag = np.asarray(imag, dtype=np.float64)
    if real.ndim not in (1, 2) or imag.shape != real.shape:
        raise ValueError("real and imaginary arrays must have the same 1-D/2-D shape")
    length = real.shape[-1]
    if transform_name == "int_wht_sequency":
        power = (real**2 + imag**2) / (
            float(length**2) * _FULL_SCALE_INT16**2
        )
        frequencies = np.arange(length, dtype=np.float64) * (
            sample_rate / (2.0 * length)
        )
        return power, frequencies

    bins = length // 2 + 1
    power = (real[..., :bins] ** 2 + imag[..., :bins] ** 2) / (
        float(length**2) * _FULL_SCALE_INT16**2
    )
    if bins > 2:
        power[..., 1:-1] *= 2.0
    frequencies = np.arange(bins, dtype=np.float64) * sample_rate / length
    return power, frequencies


def frame_signal(samples: np.ndarray, frame_length: int) -> np.ndarray:
    """Split a sample vector into rectangular frames, zero-padding the tail."""

    _validate_length(frame_length)
    source = np.asarray(samples, dtype=np.int64).reshape(-1)
    frame_count = int(np.ceil(source.size / frame_length)) if source.size else 0
    padded_length = frame_count * frame_length
    if padded_length == 0:
        return np.empty((0, frame_length), dtype=np.int64)
    padded = np.zeros(padded_length, dtype=np.int64)
    padded[: source.size] = source
    return padded.reshape(frame_count, frame_length)

