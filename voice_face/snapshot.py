"""Snapshot integrity validation and exact replay."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .assets import CharacterAsset, VisemeTable, load_character_asset, load_viseme_table
from .config import GenerationConfig
from .errors import BusinessError, E_INPUT, E_SNAPSHOT
from .pipeline import (
    DEFAULT_ASSET_PATH,
    DEFAULT_VISEME_PATH,
    execute_clip,
    validate_replay_expected,
    write_clip_artifacts,
)
from .util import file_sha256, load_json, payload_sha256


def load_snapshot(path: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load a snapshot and validate its checksum before returning its payload."""

    source = Path(path)
    if not source.is_file():
        raise BusinessError(E_INPUT, f"快照文件不存在: {source}")
    try:
        document = load_json(source)
    except (OSError, ValueError) as exc:
        raise BusinessError(E_SNAPSHOT, f"快照 JSON 无法解析: {exc}") from None
    if not isinstance(document, dict):
        raise BusinessError(E_SNAPSHOT, "快照根节点必须为对象")
    payload = document.get("payload")
    checksum = document.get("checksum")
    if not isinstance(payload, dict) or not isinstance(checksum, str):
        raise BusinessError(E_SNAPSHOT, "快照缺少 payload 或 checksum")
    actual = payload_sha256(payload)
    if actual != checksum:
        raise BusinessError(
            E_SNAPSHOT,
            "快照内容校验失败，疑似被人工修改，拒绝复用",
            details={"expected": checksum, "actual": actual},
        )
    if payload.get("schema") != "voice-face-snapshot/v1":
        raise BusinessError(E_SNAPSHOT, "不支持的快照版本")
    required = {
        "clip",
        "source",
        "emotion",
        "seed",
        "steps",
        "smoothing",
        "config",
        "generation_config",
        "asset",
        "viseme_table",
        "output",
    }
    missing = sorted(required - set(payload))
    if missing:
        raise BusinessError(
            E_SNAPSHOT,
            f"快照缺少字段: {', '.join(missing)}",
        )
    return document, payload


def _safe_source_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise BusinessError(E_SNAPSHOT, f"快照 {label} 文件名无效")
    name = Path(value)
    if name.is_absolute() or name.name != value or ".." in name.parts:
        raise BusinessError(
            E_SNAPSHOT, f"快照 {label} 必须是纯文件名"
        )
    return value


def _verify_digest(
    path: Path, expected: Any, label: str
) -> None:
    if not path.is_file():
        raise BusinessError(E_INPUT, f"{label}不存在: {path}")
    actual = file_sha256(path)
    if actual != expected:
        raise BusinessError(
            E_SNAPSHOT,
            f"{label}摘要与快照不一致，拒绝复用",
            details={"expected": expected, "actual": actual},
        )


def replay_snapshot(
    snapshot_path: str | Path,
    audio_dir: str | Path,
    annotation_dir: str | Path,
    output_dir: str | Path,
    asset: CharacterAsset | None = None,
    visemes: VisemeTable | None = None,
) -> Any:
    """Re-run a snapshot and require byte-identical logical output.

    Files are written only after the generated parameter and deformation
    payloads match the digests recorded on the first run.
    """

    document, payload = load_snapshot(snapshot_path)
    source = payload.get("source")
    if not isinstance(source, dict):
        raise BusinessError(E_SNAPSHOT, "快照 source 字段无效")
    audio_name = _safe_source_name(source.get("audio_file"), "audio_file")
    annotation_name = _safe_source_name(
        source.get("annotation_file"), "annotation_file"
    )
    audio_path = Path(audio_dir) / audio_name
    annotation_path = Path(annotation_dir) / annotation_name
    _verify_digest(
        audio_path, source.get("audio_sha256"), "语音片段"
    )
    _verify_digest(
        annotation_path, source.get("annotation_sha256"), "音素标注"
    )

    asset = asset or load_character_asset(DEFAULT_ASSET_PATH)
    visemes = visemes or load_viseme_table(DEFAULT_VISEME_PATH)
    asset_summary = payload.get("asset")
    viseme_summary = payload.get("viseme_table")
    if not isinstance(asset_summary, dict) or not isinstance(
        viseme_summary, dict
    ):
        raise BusinessError(E_SNAPSHOT, "快照资产摘要无效")
    if (
        asset_summary.get("version") != asset.version
        or asset_summary.get("source_sha256") != asset.source_sha256
    ):
        raise BusinessError(
            E_SNAPSHOT,
            "当前角色资产与快照记录的版本或摘要不一致",
            details={
                "snapshot_version": asset_summary.get("version"),
                "current_version": asset.version,
            },
        )
    if viseme_summary.get("source_sha256") != visemes.source_sha256:
        raise BusinessError(
            E_SNAPSHOT,
            "当前音素-口型对照表与快照摘要不一致",
        )

    try:
        config = GenerationConfig.from_dict(payload["generation_config"])
    except (TypeError, ValueError) as exc:
        raise BusinessError(E_SNAPSHOT, f"快照配置无效: {exc}") from None
    if payload.get("seed") != config.seed or payload.get("steps") != config.steps:
        raise BusinessError(E_SNAPSHOT, "快照种子/步数与配置不一致")
    emotion = payload.get("emotion")
    if not isinstance(emotion, str) or not emotion.strip():
        raise BusinessError(E_SNAPSHOT, "快照情绪标签无效")

    artifacts = execute_clip(
        audio_path=audio_path,
        annotation_path=annotation_path,
        emotion_label=emotion,
        config=config,
        asset=asset,
        visemes=visemes,
    )
    validate_replay_expected(artifacts, payload)
    write_clip_artifacts(
        artifacts,
        output_dir,
        snapshot_document=document,
    )
    return artifacts
