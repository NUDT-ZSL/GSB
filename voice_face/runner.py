"""Batch directory scanning and per-clip failure isolation."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .assets import CharacterAsset, VisemeTable, load_character_asset, load_viseme_table
from .config import GenerationConfig
from .errors import (
    BusinessError,
    E_EMOTION,
    E_INPUT,
    E_INTERNAL,
    E_OUTPUT,
)
from .pipeline import (
    DEFAULT_ASSET_PATH,
    DEFAULT_VISEME_PATH,
    execute_clip,
    write_clip_artifacts,
)
from .util import load_json, write_json_atomic


def _normalize_clip_key(value: str) -> str:
    name = Path(value.strip()).name
    suffixes = "".join(Path(name).suffixes)
    if suffixes:
        return name[: -len(suffixes)]
    return Path(name).stem


def _emotion_value(value: Any, row_label: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        candidate = value.get("emotion", value.get("label"))
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    raise BusinessError(
        E_EMOTION, f"情绪标签表 {row_label} 的情绪标签缺失或无效"
    )


def load_emotion_table(path: str | Path) -> dict[str, str]:
    source = Path(path)
    if not source.is_file():
        raise BusinessError(E_INPUT, f"情绪标签表不存在: {source}")
    suffix = source.suffix.lower()
    rows: list[dict[str, Any]] = []
    if suffix in {".csv", ".tsv"}:
        try:
            delimiter = "\t" if suffix == ".tsv" else ","
            with source.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle, delimiter=delimiter)
                rows = [
                    {
                        str(key).strip().lower(): value
                        for key, value in row.items()
                    }
                    for row in reader
                ]
        except (OSError, csv.Error, UnicodeError) as exc:
            raise BusinessError(
                E_EMOTION, f"情绪标签表 CSV 无法解析: {exc}"
            ) from None
    elif suffix == ".json":
        try:
            root = load_json(source)
        except (OSError, ValueError) as exc:
            raise BusinessError(
                E_EMOTION, f"情绪标签表 JSON 无法解析: {exc}"
            ) from None
        if isinstance(root, list):
            rows = [row for row in root if isinstance(row, dict)]
        elif isinstance(root, dict) and isinstance(root.get("clips"), list):
            rows = [row for row in root["clips"] if isinstance(row, dict)]
        elif isinstance(root, dict):
            for clip, value in root.items():
                if isinstance(value, dict):
                    row = dict(value)
                    row.setdefault("clip", clip)
                    rows.append(row)
                else:
                    rows.append({"clip": clip, "emotion": value})
        else:
            raise BusinessError(E_EMOTION, "情绪标签表 JSON 结构无效")
    else:
        raise BusinessError(
            E_EMOTION, f"不支持的情绪标签表格式: {source.suffix}"
        )
    if not rows:
        raise BusinessError(E_EMOTION, "情绪标签表为空")

    mapping: dict[str, str] = {}
    for index, row in enumerate(rows, start=2):
        normalized = {
            str(key).strip().lower(): value for key, value in row.items()
        }
        clip_raw = None
        for key in ("clip", "id", "file", "name", "audio"):
            if key in normalized and normalized[key] is not None:
                clip_raw = str(normalized[key])
                break
        if clip_raw is None or not clip_raw.strip():
            raise BusinessError(
                E_EMOTION, f"情绪标签表第 {index} 行缺少片段名"
            )
        emotion_raw = None
        for key in ("emotion", "label", "emotion_label", "emotion_tag"):
            if key in normalized:
                emotion_raw = normalized[key]
                break
        if emotion_raw is None:
            raise BusinessError(
                E_EMOTION, f"情绪标签表第 {index} 行缺少情绪标签"
            )
        key = _normalize_clip_key(clip_raw)
        emotion = _emotion_value(emotion_raw, f"第 {index} 行")
        if key in mapping and mapping[key] != emotion:
            raise BusinessError(
                E_EMOTION, f"情绪标签表中片段 {key} 存在冲突标签"
            )
        mapping[key] = emotion
    if not mapping:
        raise BusinessError(E_EMOTION, "情绪标签表没有有效记录")
    return mapping


def _discover_audio(audio_dir: str | Path) -> list[Path]:
    directory = Path(audio_dir)
    if not directory.is_dir():
        raise BusinessError(E_INPUT, f"语音片段目录不存在: {directory}")
    files = sorted(
        [
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in {".wav", ".npy"}
        ],
        key=lambda path: path.name,
    )
    if not files:
        raise BusinessError(E_INPUT, f"语音片段目录为空: {directory}")
    return files


def _find_annotation(annotation_dir: Path, audio: Path) -> Path | None:
    stem = audio.stem
    candidates = [
        annotation_dir / f"{stem}.json",
        annotation_dir / f"{stem}.csv",
        annotation_dir / f"{stem}.tsv",
        annotation_dir / f"{stem}.phonemes.json",
        annotation_dir / f"{stem}.phonemes.csv",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _error_result(
    clip: str, error: BusinessError
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "clip": clip,
        "status": "failed",
        "code": error.code,
        "message": error.message,
    }
    if error.component is not None:
        result["component"] = error.component
    if error.details:
        result["details"] = error.details
    return result


def _write_summary(output_dir: Path, summary: dict[str, Any]) -> None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        write_json_atomic(output_dir / "summary.json", summary)
    except OSError as exc:
        raise BusinessError(
            E_OUTPUT, f"无法写入批处理汇总: {exc}"
        ) from None


def _global_failure_summary(
    output_dir: Path,
    config: GenerationConfig,
    audio_files: list[Path],
    error: BusinessError,
) -> dict[str, Any]:
    results = [_error_result(path.stem, error) for path in audio_files]
    summary = {
        "schema": "voice-face-batch-summary/v1",
        "status": "failed",
        "code": error.code,
        "message": error.message,
        "component": error.component,
        "config": config.to_dict(),
        "counts": {
            "total": len(results),
            "ok": 0,
            "failed": len(results),
        },
        "results": results,
    }
    if error.details:
        summary["details"] = error.details
    _write_summary(output_dir, summary)
    return summary


def run_batch(
    audio_dir: str | Path,
    annotation_dir: str | Path,
    emotion_file: str | Path,
    output_dir: str | Path,
    config: GenerationConfig | None = None,
    asset: CharacterAsset | None = None,
    visemes: VisemeTable | None = None,
    asset_path: str | Path | None = None,
    viseme_path: str | Path | None = None,
) -> dict[str, Any]:
    """Process every clip independently and always emit a batch summary."""

    config = config or GenerationConfig()
    config.validate()
    output = Path(output_dir)
    try:
        audio_files = _discover_audio(audio_dir)
    except BusinessError as error:
        _write_summary(
            output,
            {
                "schema": "voice-face-batch-summary/v1",
                "status": "failed",
                "code": error.code,
                "message": error.message,
                "config": config.to_dict(),
                "counts": {"total": 0, "ok": 0, "failed": 0},
                "results": [],
            },
        )
        return load_json(output / "summary.json")

    stems: dict[str, Path] = {}
    duplicate_errors: dict[str, BusinessError] = {}
    for path in audio_files:
        if path.stem in stems:
            duplicate_errors[path.stem] = BusinessError(
                E_INPUT, f"片段名重复: {path.stem}"
            )
        else:
            stems[path.stem] = path

    try:
        asset = asset or load_character_asset(asset_path or DEFAULT_ASSET_PATH)
        visemes = visemes or load_viseme_table(
            viseme_path or DEFAULT_VISEME_PATH
        )
    except BusinessError as error:
        return _global_failure_summary(output, config, audio_files, error)
    try:
        emotions = load_emotion_table(emotion_file)
    except BusinessError as error:
        return _global_failure_summary(output, config, audio_files, error)

    annotation_root = Path(annotation_dir)
    results: list[dict[str, Any]] = []
    for stem in sorted(stems):
        audio_path = stems[stem]
        if stem in duplicate_errors:
            results.append(_error_result(stem, duplicate_errors[stem]))
            continue
        annotation_path = _find_annotation(annotation_root, audio_path)
        if annotation_path is None:
            results.append(
                _error_result(
                    stem,
                    BusinessError(
                        E_INPUT,
                        f"片段 {stem} 缺少同名音素标注",
                    ),
                )
            )
            continue
        if stem not in emotions:
            results.append(
                _error_result(
                    stem,
                    BusinessError(
                        E_EMOTION,
                        f"情绪标签表缺少片段 {stem}",
                    ),
                )
            )
            continue
        clip_output = output / "clips" / stem
        try:
            artifacts = execute_clip(
                audio_path=audio_path,
                annotation_path=annotation_path,
                emotion_label=emotions[stem],
                config=config,
                asset=asset,
                visemes=visemes,
            )
            files = write_clip_artifacts(artifacts, clip_output)
        except BusinessError as error:
            results.append(_error_result(stem, error))
            continue
        except Exception as exc:
            results.append(
                _error_result(
                    stem,
                    BusinessError(E_INTERNAL, f"片段处理异常: {exc}"),
                )
            )
            continue
        results.append(
            {
                "clip": stem,
                "status": "ok",
                "code": "OK",
                "emotion": emotions[stem],
                "frame_count": artifacts.features.frame_count,
                "low_score_count": len(artifacts.verification.low_segments),
                "clipped_frame_count": int(
                    artifacts.generated.clipped_frames.sum()
                ),
                "silent_frame_count": int(
                    artifacts.generated.silent_frames.sum()
                ),
                "output_dir": str(clip_output),
                "files": files,
            }
        )

    ok_count = sum(1 for result in results if result["status"] == "ok")
    failed_count = len(results) - ok_count
    if failed_count == 0:
        status = "completed"
    elif ok_count > 0:
        status = "partial_failure"
    else:
        status = "failed"
    summary = {
        "schema": "voice-face-batch-summary/v1",
        "status": status,
        "config": config.to_dict(),
        "counts": {
            "total": len(results),
            "ok": ok_count,
            "failed": failed_count,
        },
        "results": results,
    }
    _write_summary(output, summary)
    return summary
