"""Single-clip orchestration: analysis, generation, verification and snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .annotations import FramePhonemeMap, map_intervals_to_frames, load_phoneme_intervals
from .assets import CharacterAsset, VisemeTable, load_character_asset, load_viseme_table
from .audio import AudioFeatures, analyze_audio, audio_summary
from .config import GenerationConfig
from .errors import BusinessError, E_REPRO, E_SNAPSHOT
from .generation import GenerationResult, apply_mesh_deformation, generate_parameters
from .util import (
    file_sha256,
    payload_sha256,
    stable_floats,
    write_json_atomic,
)
from .verification import VerificationResult, verify_phonemes


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ASSET_PATH = REPO_ROOT / "assets" / "character_asset.json"
DEFAULT_VISEME_PATH = REPO_ROOT / "assets" / "phoneme_viseme.json"


@dataclass
class ClipArtifacts:
    clip: str
    audio_path: Path
    annotation_path: Path
    emotion_label: str
    config: GenerationConfig
    asset: CharacterAsset
    visemes: VisemeTable
    features: AudioFeatures
    frame_map: FramePhonemeMap
    generated: GenerationResult
    verification: VerificationResult
    parameters_payload: dict[str, Any]
    deformation_payload: dict[str, Any]
    verification_payload: dict[str, Any]
    condition_payload: dict[str, Any]
    snapshot_payload: dict[str, Any]
    snapshot_document: dict[str, Any]
    parameter_sha256: str
    deformation_sha256: str


def _component_bounds(asset: CharacterAsset) -> dict[str, dict[str, float]]:
    return {
        name: {
            "minimum": component.minimum,
            "maximum": component.maximum,
        }
        for name, component in asset.components.items()
    }


def _parameters_payload(
    clip: str,
    features: AudioFeatures,
    generated: GenerationResult,
    asset: CharacterAsset,
    frame_map: FramePhonemeMap,
) -> dict[str, Any]:
    frame_flags = []
    for frame_index in range(features.frame_count):
        frame_flags.append(
            {
                "frame": frame_index,
                "time_sec": round(
                    float(features.starts[frame_index]) / features.sample_rate,
                    10,
                ),
                "phoneme": frame_map.primary_names[frame_index],
                "clipped": bool(generated.clipped_frames[frame_index]),
                "silent": bool(generated.silent_frames[frame_index]),
                "smooth_protected": bool(
                    generated.protected_frames[frame_index]
                ),
                "boundary_frame": frame_index in frame_map.boundary_frames,
            }
        )
    return {
        "schema": "voice-face-parameters/v1",
        "clip": clip,
        "sample_rate": features.sample_rate,
        "hop_samples": features.hop_samples,
        "frame_size": features.frame_size,
        "frames_per_second": round(features.frames_per_second, 10),
        "frame_count": features.frame_count,
        "components": list(generated.components),
        "component_bounds": _component_bounds(asset),
        "params_per_frame": stable_floats(generated.params),
        "mouth_openness": stable_floats(generated.mouth_openness()),
        "mouth_width": stable_floats(generated.mouth_width()),
        "clipped_frames": [
            int(index) for index in np.flatnonzero(generated.clipped_frames)
        ],
        "silent_frames": [
            int(index) for index in np.flatnonzero(generated.silent_frames)
        ],
        "smooth_protected_frames": [
            int(index) for index in np.flatnonzero(generated.protected_frames)
        ],
        "frame_flags": frame_flags,
    }


def _deformation_payload(
    clip: str,
    vertices: np.ndarray,
    generated: GenerationResult,
    asset: CharacterAsset,
) -> dict[str, Any]:
    return {
        "schema": "voice-face-deformation/v1",
        "clip": clip,
        "vertex_count": asset.vertex_count,
        "frame_count": int(vertices.shape[0]),
        "components": list(generated.components),
        "vertices_per_frame": stable_floats(vertices),
        "clipped_frames": [
            int(index) for index in np.flatnonzero(generated.clipped_frames)
        ],
        "silent_frames": [
            int(index) for index in np.flatnonzero(generated.silent_frames)
        ],
    }


def _condition_payload(
    clip: str,
    features: AudioFeatures,
    frame_map: FramePhonemeMap,
) -> dict[str, Any]:
    max_rms = max(float(np.max(features.rms)), 1e-12)
    frames = []
    for frame_index in range(features.frame_count):
        frames.append(
            {
                "frame": frame_index,
                "time_sec": round(
                    float(features.starts[frame_index]) / features.sample_rate,
                    10,
                ),
                "rms": round(float(features.rms[frame_index]), 10),
                "rms_normalized": round(
                    float(features.rms[frame_index] / max_rms), 10
                ),
                "energy": round(float(features.energy[frame_index]), 10),
                "f0_hz": round(float(features.f0_hz[frame_index]), 10),
                "voiced": bool(features.voiced[frame_index]),
                "phoneme": frame_map.primary_names[frame_index],
                "phoneme_weights": {
                    name: round(float(weight), 10)
                    for name, weight in sorted(
                        frame_map.weights_by_name[frame_index].items()
                    )
                },
                "boundary_frame": frame_index in frame_map.boundary_frames,
                "high_energy_candidate": bool(
                    features.high_energy[frame_index]
                ),
                "silent": bool(features.silent[frame_index]),
            }
        )
    return {
        "schema": "voice-face-condition-features/v1",
        "clip": clip,
        "sample_rate": features.sample_rate,
        "hop_samples": features.hop_samples,
        "frame_size": features.frame_size,
        "frame_count": features.frame_count,
        "boundary_frames": list(frame_map.boundary_frames),
        "unlabeled_frames": list(frame_map.unlabeled_frames),
        "frames": frames,
    }


def _build_snapshot(
    clip: str,
    audio_path: Path,
    annotation_path: Path,
    emotion_label: str,
    config: GenerationConfig,
    asset: CharacterAsset,
    visemes: VisemeTable,
    features: AudioFeatures,
    frame_map: FramePhonemeMap,
    generated: GenerationResult,
    parameters_payload: dict[str, Any],
    deformation_payload: dict[str, Any],
    verification_payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    parameter_digest = payload_sha256(parameters_payload)
    deformation_digest = payload_sha256(deformation_payload)
    verification_digest = payload_sha256(verification_payload)
    payload = {
        "schema": "voice-face-snapshot/v1",
        "clip": clip,
        "source": {
            "audio_file": audio_path.name,
            "annotation_file": annotation_path.name,
            "audio_sha256": file_sha256(audio_path),
            "annotation_sha256": frame_map.source_sha256,
        },
        "audio_summary": audio_summary(features),
        "annotation_summary": frame_map.to_summary(),
        "emotion": emotion_label,
        "emotion_profile": {
            "valence": generated.emotion.valence,
            "arousal": generated.emotion.arousal,
            "smile": generated.emotion.smile,
            "brow_raise": generated.emotion.brow_raise,
            "jaw_bias": generated.emotion.jaw_bias,
            "width_bias": generated.emotion.width_bias,
        },
        "seed": config.seed,
        "steps": config.steps,
        "smoothing": {
            "window": config.smooth_window,
            "alpha": config.smooth_alpha,
            "strength_threshold": config.smooth_strength_threshold,
        },
        "config": config.snapshot_dict(),
        "generation_config": config.to_dict(),
        "asset": asset.to_summary(),
        "viseme_table": visemes.to_summary(),
        "output": {
            "parameters_sha256": parameter_digest,
            "deformation_sha256": deformation_digest,
            "verification_sha256": verification_digest,
        },
    }
    document = {
        "payload": payload,
        "checksum": payload_sha256(payload),
    }
    return payload, document, parameter_digest, deformation_digest


def execute_clip(
    audio_path: str | Path,
    annotation_path: str | Path,
    emotion_label: str,
    config: GenerationConfig,
    asset: CharacterAsset,
    visemes: VisemeTable,
) -> ClipArtifacts:
    """Generate one clip without writing files."""

    config.validate()
    audio = Path(audio_path)
    annotation = Path(annotation_path)
    clip = audio.stem
    features = analyze_audio(audio, config)
    intervals, annotation_digest = load_phoneme_intervals(
        annotation, features.duration_sec
    )
    frame_map = map_intervals_to_frames(
        intervals=intervals,
        samples=features.samples,
        sample_rate=features.sample_rate,
        hop_samples=features.hop_samples,
        frame_count=features.frame_count,
        source_path=annotation,
        source_sha256=annotation_digest,
    )
    generated = generate_parameters(
        features=features,
        frame_map=frame_map,
        asset=asset,
        visemes=visemes,
        config=config,
        emotion_label=emotion_label,
    )
    verification = verify_phonemes(
        clip=clip,
        generated=generated,
        frame_map=frame_map,
        visemes=visemes,
        config=config,
    )
    vertices = apply_mesh_deformation(generated.params, asset)
    parameters_payload = _parameters_payload(
        clip, features, generated, asset, frame_map
    )
    deformation_payload = _deformation_payload(
        clip, vertices, generated, asset
    )
    verification_payload = verification.to_payload(clip)
    condition_payload = _condition_payload(clip, features, frame_map)
    (
        snapshot_payload,
        snapshot_document,
        parameter_digest,
        deformation_digest,
    ) = _build_snapshot(
        clip=clip,
        audio_path=audio,
        annotation_path=annotation,
        emotion_label=emotion_label,
        config=config,
        asset=asset,
        visemes=visemes,
        features=features,
        frame_map=frame_map,
        generated=generated,
        parameters_payload=parameters_payload,
        deformation_payload=deformation_payload,
        verification_payload=verification_payload,
    )
    return ClipArtifacts(
        clip=clip,
        audio_path=audio,
        annotation_path=annotation,
        emotion_label=emotion_label,
        config=config,
        asset=asset,
        visemes=visemes,
        features=features,
        frame_map=frame_map,
        generated=generated,
        verification=verification,
        parameters_payload=parameters_payload,
        deformation_payload=deformation_payload,
        verification_payload=verification_payload,
        condition_payload=condition_payload,
        snapshot_payload=snapshot_payload,
        snapshot_document=snapshot_document,
        parameter_sha256=parameter_digest,
        deformation_sha256=deformation_digest,
    )


def write_clip_artifacts(
    artifacts: ClipArtifacts,
    output_dir: str | Path,
    snapshot_document: dict[str, Any] | None = None,
) -> dict[str, str]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    files = {
        "parameters": target / "parameters.json",
        "deformation": target / "deformation.json",
        "verification": target / "low_score_segments.json",
        "condition_features": target / "condition_features.json",
        "snapshot": target / "snapshot.json",
    }
    write_json_atomic(files["condition_features"], artifacts.condition_payload)
    write_json_atomic(files["parameters"], artifacts.parameters_payload)
    write_json_atomic(files["deformation"], artifacts.deformation_payload)
    write_json_atomic(files["verification"], artifacts.verification_payload)
    write_json_atomic(
        files["snapshot"],
        snapshot_document or artifacts.snapshot_document,
    )
    return {key: str(value) for key, value in files.items()}


def generate_clip(
    audio_path: str | Path,
    annotation_path: str | Path,
    emotion_label: str,
    output_dir: str | Path,
    config: GenerationConfig | None = None,
    asset: CharacterAsset | None = None,
    visemes: VisemeTable | None = None,
) -> ClipArtifacts:
    """Generate a clip and write its parameters, mesh, scores and snapshot."""

    config = config or GenerationConfig()
    asset = asset or load_character_asset(DEFAULT_ASSET_PATH)
    visemes = visemes or load_viseme_table(DEFAULT_VISEME_PATH)
    artifacts = execute_clip(
        audio_path=audio_path,
        annotation_path=annotation_path,
        emotion_label=emotion_label,
        config=config,
        asset=asset,
        visemes=visemes,
    )
    write_clip_artifacts(artifacts, output_dir)
    return artifacts


def validate_replay_expected(
    artifacts: ClipArtifacts, expected_payload: dict[str, Any]
) -> None:
    expected_output = expected_payload.get("output")
    if not isinstance(expected_output, dict):
        raise BusinessError(E_SNAPSHOT, "快照缺少 output 摘要")
    if artifacts.parameter_sha256 != expected_output.get("parameters_sha256"):
        raise BusinessError(
            E_REPRO,
            "按快照重跑得到的逐帧参数与首次不一致",
            details={
                "expected": expected_output.get("parameters_sha256"),
                "actual": artifacts.parameter_sha256,
            },
        )
    if artifacts.deformation_sha256 != expected_output.get("deformation_sha256"):
        raise BusinessError(
            E_REPRO,
            "按快照重跑得到的网格形变序列与首次不一致",
            details={
                "expected": expected_output.get("deformation_sha256"),
                "actual": artifacts.deformation_sha256,
            },
        )
