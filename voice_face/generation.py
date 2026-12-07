"""Deterministic conditional latent generator and facial parameter constraints."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
import numpy as np

from .annotations import FramePhonemeMap
from .assets import CharacterAsset, VisemeTable
from .audio import AudioFeatures
from .config import GenerationConfig


PLOSIVE_PHONEMES = {
    "P",
    "B",
    "T",
    "D",
    "K",
    "G",
    "CH",
    "JH",
}
LATENT_WIDTH = 24


@dataclass(frozen=True)
class EmotionProfile:
    label: str
    valence: float
    arousal: float
    smile: float
    brow_raise: float
    jaw_bias: float
    width_bias: float


_EMOTION_PROFILES: dict[str, EmotionProfile] = {
    "neutral": EmotionProfile("neutral", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    "happy": EmotionProfile("happy", 0.75, 0.45, 0.50, 0.10, 0.04, 0.02),
    "sad": EmotionProfile("sad", -0.70, -0.35, -0.28, -0.12, -0.06, -0.04),
    "angry": EmotionProfile("angry", -0.55, 0.80, -0.32, 0.22, 0.10, -0.02),
    "surprised": EmotionProfile("surprised", 0.25, 0.85, 0.08, 0.45, 0.14, 0.01),
    "fear": EmotionProfile("fear", -0.35, 0.70, -0.12, 0.30, 0.04, -0.03),
    "disgust": EmotionProfile("disgust", -0.60, 0.35, -0.35, 0.05, -0.02, -0.05),
}


@dataclass(frozen=True)
class GenerationResult:
    components: tuple[str, ...]
    params: np.ndarray
    protected_frames: np.ndarray
    clipped_frames: np.ndarray
    silent_frames: np.ndarray
    target_openness: np.ndarray
    target_width: np.ndarray
    emotion: EmotionProfile
    latent_width: int

    @property
    def frame_count(self) -> int:
        return int(self.params.shape[0])

    def component(self, name: str) -> np.ndarray:
        return self.params[:, self.components.index(name)]

    def mouth_openness(self) -> np.ndarray:
        return np.asarray(self.component("jaw_open"), dtype=np.float64)

    def mouth_width(self) -> np.ndarray:
        return np.asarray(self.component("mouth_wide"), dtype=np.float64)


def emotion_profile(label: str) -> EmotionProfile:
    """Return a stable profile, including for user-defined emotion labels."""

    key = label.strip().lower()
    builtin = _EMOTION_PROFILES.get(key)
    if builtin is not None:
        return builtin
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    values = [
        (int.from_bytes(digest[offset : offset + 4], "little") / 2**32) * 2.0 - 1.0
        for offset in range(0, 24, 4)
    ]
    return EmotionProfile(
        label=label.strip(),
        valence=round(values[0], 6),
        arousal=round(values[1], 6),
        smile=round(values[2] * 0.40, 6),
        brow_raise=round(values[3] * 0.35, 6),
        jaw_bias=round(values[4] * 0.10, 6),
        width_bias=round(values[5] * 0.05, 6),
    )


def emotion_features(profile: EmotionProfile) -> np.ndarray:
    return np.asarray(
        [
            1.0,
            profile.valence,
            profile.arousal,
            profile.smile,
            profile.brow_raise,
            profile.jaw_bias,
            profile.width_bias,
        ],
        dtype=np.float64,
    )


def _phoneme_condition_vectors(
    frame_map: FramePhonemeMap, visemes: VisemeTable
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    phoneme_names = sorted(visemes.entries)
    phoneme_to_index = {
        phoneme: index for index, phoneme in enumerate(phoneme_names)
    }
    frame_count = len(frame_map.primary_names)
    one_hot = np.zeros((frame_count, len(phoneme_names)), dtype=np.float64)
    target_open = np.zeros(frame_count, dtype=np.float64)
    target_width = np.zeros(frame_count, dtype=np.float64)

    for frame_index, weights in enumerate(frame_map.weights_by_name):
        for phoneme, weight in weights.items():
            key = phoneme.strip().upper()
            entry = visemes.require(key)
            index = phoneme_to_index[key]
            one_hot[frame_index, index] += weight
            target_open[frame_index] += weight * entry.openness_mid
            target_width[frame_index] += weight * entry.width_mid
    return one_hot, target_open, target_width, phoneme_names


def _condition_features(
    features: AudioFeatures,
    frame_map: FramePhonemeMap,
    visemes: VisemeTable,
    profile: EmotionProfile,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    one_hot, target_open, target_width, _ = _phoneme_condition_vectors(
        frame_map, visemes
    )
    max_rms = max(float(np.max(features.rms)), 1e-12)
    energy_norm = np.clip(features.rms / max_rms, 0.0, 1.0)
    log_f0 = np.zeros(features.frame_count, dtype=np.float64)
    if features.voiced.any():
        voiced_values = features.f0_hz[features.voiced]
        f0_low = max(1e-6, float(np.min(voiced_values)))
        f0_high = max(f0_low + 1e-6, float(np.max(voiced_values)))
        log_f0[features.voiced] = (
            np.log(features.f0_hz[features.voiced]) - np.log(f0_low)
        ) / (np.log(f0_high) - np.log(f0_low))
    boundary = np.asarray(
        [
            1.0 if frame_index in frame_map.boundary_frames else 0.0
            for frame_index in range(features.frame_count)
        ],
        dtype=np.float64,
    )
    silent = features.silent.astype(np.float64)
    high = features.high_energy.astype(np.float64)
    accent = np.maximum(0.0, energy_norm - 0.70)
    scalar_features = np.column_stack(
        [
            energy_norm,
            log_f0,
            features.voiced.astype(np.float64),
            boundary,
            silent,
            high,
            accent,
        ]
    )
    emotion = np.tile(emotion_features(profile), (features.frame_count, 1))
    matrix = np.concatenate([one_hot, scalar_features, emotion], axis=1)
    # Keep feature magnitudes bounded before the random projection.
    matrix = np.clip(matrix, -2.0, 2.0)
    return matrix, target_open, target_width


def _target_parameters(
    asset: CharacterAsset,
    target_open: np.ndarray,
    target_width: np.ndarray,
    energy_norm: np.ndarray,
    profile: EmotionProfile,
) -> np.ndarray:
    frame_count = target_open.size
    components = list(asset.components)
    target = np.zeros((frame_count, len(components)), dtype=np.float64)
    acoustic = 0.78 + 0.22 * energy_norm
    accent = np.maximum(0.0, energy_norm - 0.72)
    for column, name in enumerate(components):
        component = asset.components[name]
        if name == "jaw_open":
            value = (
                target_open * acoustic
                + profile.jaw_bias
                + 0.13 * accent
            )
        elif name == "mouth_wide":
            value = target_width + profile.width_bias
        elif name == "smile":
            value = (
                profile.smile
                + 0.10 * (target_width - 0.45)
                + 0.04 * profile.valence
            )
        elif name == "brow_raise":
            value = (
                profile.brow_raise
                + 0.06 * accent
                + 0.03 * profile.arousal
            )
        else:
            value = np.full(
                frame_count,
                component.neutral_value + 0.04 * profile.arousal,
                dtype=np.float64,
            )
        target[:, column] = np.clip(
            value, component.minimum - 0.30, component.maximum + 0.30
        )
    return target


def _generate_incrementally(
    condition_matrix: np.ndarray,
    target: np.ndarray,
    config: GenerationConfig,
) -> np.ndarray:
    """Generate parameter increments with a fixed-seed NumPy RNG.

    A seeded projection turns frame conditions into a latent sequence. The
    timestep loop then repeatedly proposes a residual correction plus decaying
    noise. All state is local, so reruns with the same inputs are bit-stable.
    """

    rng = np.random.default_rng(config.seed)
    frame_count, feature_dim = condition_matrix.shape
    latent_width = LATENT_WIDTH
    projection = rng.normal(
        0.0, 1.0 / np.sqrt(feature_dim), size=(feature_dim, latent_width)
    )
    bias = rng.normal(0.0, 0.02, size=(latent_width,))
    latent = np.tanh(condition_matrix @ projection + bias)

    component_count = target.shape[1]
    latent_projection = rng.normal(
        0.0, 0.012, size=(latent_width, component_count)
    )
    conditioned_target = target + latent @ latent_projection
    state = np.zeros_like(target)
    steps = config.steps
    for step in range(steps):
        remaining = steps - step
        decay = remaining / steps
        noise = rng.normal(size=(frame_count, component_count))
        proposal = conditioned_target + config.noise_scale * decay * noise
        gain = 1.0 / remaining
        state += (proposal - state) * gain
    return state


def _adaptive_smooth(
    params: np.ndarray,
    features: AudioFeatures,
    frame_map: FramePhonemeMap,
    config: GenerationConfig,
) -> tuple[np.ndarray, np.ndarray]:
    max_rms = max(float(np.max(features.rms)), 1e-12)
    energy_norm = np.clip(features.rms / max_rms, 0.0, 1.0)
    radius = config.smooth_window // 2
    padded_energy = np.pad(energy_norm, radius, mode="edge")
    kernel = np.ones(config.smooth_window, dtype=np.float64)
    kernel /= kernel.sum()
    local_energy = np.convolve(padded_energy, kernel, mode="valid")
    variation = np.abs(energy_norm - local_energy) / (local_energy + 1e-6)
    strength = 1.0 / (1.0 + 4.0 * variation)

    plosive = np.asarray(
        [name in PLOSIVE_PHONEMES for name in frame_map.primary_names],
        dtype=bool,
    )
    protect = (
        (strength < config.smooth_strength_threshold)
        | plosive
        | features.high_energy
        | features.silent
    )

    smoothed = np.empty_like(params)
    for component_index in range(params.shape[1]):
        values = params[:, component_index]
        padded = np.pad(values, radius, mode="edge")
        average = np.convolve(padded, kernel, mode="valid")
        alpha = np.where(protect, 0.0, config.smooth_alpha)
        smoothed[:, component_index] = (
            values * (1.0 - alpha) + average * alpha
        )
    return smoothed, protect


def _constrain_to_bounds(
    raw: np.ndarray, asset: CharacterAsset
) -> np.ndarray:
    """Pull out-of-range values toward neighboring in-range frames."""

    output = raw.copy()
    for column, name in enumerate(asset.components):
        component = asset.components[name]
        values = raw[:, column]
        lower = component.minimum
        upper = component.maximum
        in_range = (values >= lower) & (values <= upper)
        bad = ~in_range
        if not np.any(bad):
            continue
        good_indices = np.flatnonzero(in_range)
        if good_indices.size == 0:
            output[:, column] = np.clip(values, lower, upper)
            continue
        corrected = values.copy()
        for frame_index in np.flatnonzero(bad):
            left_position = np.searchsorted(good_indices, frame_index, side="right") - 1
            right_position = np.searchsorted(good_indices, frame_index, side="left")
            left = good_indices[left_position] if left_position >= 0 else None
            right = (
                good_indices[right_position]
                if right_position < good_indices.size
                else None
            )
            if left is not None and right is not None:
                corrected[frame_index] = np.interp(
                    frame_index,
                    [left, right],
                    [values[left], values[right]],
                )
            elif left is not None:
                corrected[frame_index] = values[left]
            elif right is not None:
                corrected[frame_index] = values[right]
            else:
                corrected[frame_index] = np.clip(values[frame_index], lower, upper)
        output[:, column] = np.clip(corrected, lower, upper)
    return output


def generate_parameters(
    features: AudioFeatures,
    frame_map: FramePhonemeMap,
    asset: CharacterAsset,
    visemes: VisemeTable,
    config: GenerationConfig,
    emotion_label: str,
) -> GenerationResult:
    config.validate()
    profile = emotion_profile(emotion_label)
    condition_matrix, target_open, target_width = _condition_features(
        features, frame_map, visemes, profile
    )
    if condition_matrix.shape[0] != features.frame_count:
        raise RuntimeError("condition/frame count mismatch")
    max_rms = max(float(np.max(features.rms)), 1e-12)
    energy_norm = np.clip(features.rms / max_rms, 0.0, 1.0)
    target = _target_parameters(
        asset, target_open, target_width, energy_norm, profile
    )
    raw = _generate_incrementally(condition_matrix, target, config)
    smoothed, protected = _adaptive_smooth(
        raw, features, frame_map, config
    )
    constrained = _constrain_to_bounds(smoothed, asset)

    components = list(asset.components)
    jaw_column = components.index("jaw_open")
    for frame_index in np.flatnonzero(features.silent):
        for column, name in enumerate(components):
            constrained[frame_index, column] = asset.components[
                name
            ].neutral_value

    clipped = features.high_energy & ~features.silent
    jaw_max = asset.components["jaw_open"].maximum
    constrained[clipped, jaw_column] = jaw_max
    constrained = _constrain_to_bounds(constrained, asset)
    constrained[clipped, jaw_column] = jaw_max

    return GenerationResult(
        components=tuple(components),
        params=constrained,
        protected_frames=protected,
        clipped_frames=clipped,
        silent_frames=features.silent,
        target_openness=target_open,
        target_width=target_width,
        emotion=profile,
        latent_width=LATENT_WIDTH,
    )


def apply_mesh_deformation(
    params: np.ndarray, asset: CharacterAsset
) -> np.ndarray:
    """Map blendshape amplitudes to per-frame vertex coordinates."""

    basis = np.stack(
        [asset.components[name].deltas for name in asset.components], axis=0
    )
    flat_deltas = basis.reshape(len(asset.components), -1)
    displacement = params @ flat_deltas
    displacement = displacement.reshape(
        params.shape[0], asset.vertex_count, 3
    )
    return asset.base_vertices[None, :, :] + displacement
