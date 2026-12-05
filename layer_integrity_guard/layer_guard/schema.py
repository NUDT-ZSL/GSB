from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .errors import GuardRequestError
from .model import (
    CacheEntry,
    CacheState,
    ClassroomEvent,
    History,
    HistoryVersion,
    LayerSpec,
    Manifest,
)
from .utils import load_json


FINGERPRINT_RE = re.compile(r"^sha256:([0-9a-fA-F]{64})$")


def normalize_fingerprint(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    match = FINGERPRINT_RE.match(value.strip())
    if match is None:
        return None
    return "sha256:" + match.group(1).lower()


def _error(
    errors: list[dict[str, Any]],
    *,
    layer_id: str | None,
    field_name: str,
    code: str,
    message: str,
) -> None:
    errors.append(
        {
            "code": code,
            "layer_id": layer_id,
            "field": field_name,
            "message": message,
        }
    )


def parse_layer_spec(
    raw_layer: Any,
    index: int,
    errors: list[dict[str, Any]],
    *,
    require_dependencies: bool = True,
    context: str = "manifest",
) -> LayerSpec | None:
    if not isinstance(raw_layer, dict):
        _error(
            errors,
            layer_id=f"#{index}",
            field_name="layers[]",
            code="E_INVALID_LAYER_OBJECT",
            message=f"{context} 第 {index + 1} 层不是对象",
        )
        return None

    raw_id = raw_layer.get("id", raw_layer.get("layer_id"))
    layer_id = str(raw_id).strip() if isinstance(raw_id, str) and raw_id.strip() else (
        str(raw_id) if raw_id is not None and not isinstance(raw_id, (dict, list)) else f"#{index}"
    )
    if not layer_id or layer_id == f"#{index}":
        _error(
            errors,
            layer_id=None,
            field_name="id",
            code="E_MISSING_LAYER_ID",
            message=f"{context} 第 {index + 1} 层缺少层标识",
        )

    length = raw_layer.get("length")
    valid_length = isinstance(length, int) and not isinstance(length, bool) and length > 0
    if "length" not in raw_layer:
        _error(
            errors,
            layer_id=layer_id if layer_id != f"#{index}" else None,
            field_name="length",
            code="E_MISSING_LENGTH",
            message=f"层 {layer_id} 缺少字节长度字段 length",
        )
    elif not valid_length:
        _error(
            errors,
            layer_id=layer_id if layer_id != f"#{index}" else None,
            field_name="length",
            code="E_INVALID_LENGTH",
            message=f"层 {layer_id} 的 length 必须是正整数，实际为 {length!r}",
        )

    fingerprint = raw_layer.get("fingerprint")
    normalized_fp = normalize_fingerprint(fingerprint)
    if "fingerprint" not in raw_layer:
        _error(
            errors,
            layer_id=layer_id if layer_id != f"#{index}" else None,
            field_name="fingerprint",
            code="E_MISSING_FINGERPRINT",
            message=f"层 {layer_id} 缺少内容指纹字段 fingerprint",
        )
    elif normalized_fp is None:
        _error(
            errors,
            layer_id=layer_id if layer_id != f"#{index}" else None,
            field_name="fingerprint",
            code="E_INVALID_FINGERPRINT_FORMAT",
            message=(
                f"层 {layer_id} 的 fingerprint 格式不合法，"
                "要求形如 sha256:<64位十六进制摘要>"
            ),
        )

    dependencies: tuple[str, ...] = ()
    if "depends_on" in raw_layer:
        raw_deps = raw_layer["depends_on"]
        if not isinstance(raw_deps, list) or not all(
            isinstance(dep, str) and dep.strip() for dep in raw_deps
        ):
            _error(
                errors,
                layer_id=layer_id if layer_id != f"#{index}" else None,
                field_name="depends_on",
                code="E_INVALID_DEPENDENCIES",
                message=f"层 {layer_id} 的 depends_on 必须是非空字符串数组",
            )
        else:
            dependencies = tuple(dep.strip() for dep in raw_deps)
    elif require_dependencies:
        _error(
            errors,
            layer_id=layer_id if layer_id != f"#{index}" else None,
            field_name="depends_on",
            code="E_MISSING_DEPENDENCIES",
            message=f"层 {layer_id} 缺少依赖层集合字段 depends_on",
        )

    if errors and any(
        error["layer_id"] == (layer_id if layer_id != f"#{index}" else None)
        and error["field"] in {"id", "length", "fingerprint", "depends_on"}
        for error in errors[-6:]
    ):
        # Keep parsing other layers so one request returns every field error.
        pass

    if not valid_length or normalized_fp is None or not layer_id:
        return None
    return LayerSpec(
        layer_id=layer_id,
        length=length,  # type: ignore[arg-type]
        fingerprint=normalized_fp,
        depends_on=dependencies,
        manifest_index=index,
        name=raw_layer.get("name") if isinstance(raw_layer.get("name"), str) else None,
    )


def load_manifest(path: str | Path) -> Manifest:
    manifest_path = Path(path)
    try:
        raw = load_json(manifest_path)
    except (OSError, json.JSONDecodeError) as exc:  # type: ignore[name-defined]
        raise GuardRequestError(
            "E_INVALID_INPUT",
            [{"layer_id": None, "field": "<manifest>", "message": f"无法读取清单: {exc}"}],
            "制品分层清单无法解析",
        ) from exc
    if not isinstance(raw, dict):
        raise GuardRequestError(
            "E_INVALID_INPUT",
            [{"layer_id": None, "field": "<root>", "message": "清单根对象必须是 JSON 对象"}],
            "制品分层清单格式错误",
        )

    raw_layers = raw.get("layers")
    errors: list[dict[str, Any]] = []
    if not isinstance(raw_layers, list) or not raw_layers:
        _error(
            errors,
            layer_id=None,
            field_name="layers",
            code="E_INVALID_LAYERS",
            message="layers 必须是非空数组",
        )
        raise GuardRequestError("E_INVALID_INPUT", errors, "制品分层清单校验失败")

    layers: list[LayerSpec] = []
    seen_ids: set[str] = set()
    for index, raw_layer in enumerate(raw_layers):
        spec = parse_layer_spec(raw_layer, index, errors, require_dependencies=True)
        if spec is None:
            continue
        if spec.layer_id in seen_ids:
            _error(
                errors,
                layer_id=spec.layer_id,
                field_name="id",
                code="E_DUPLICATE_LAYER_ID",
                message=f"层标识 {spec.layer_id} 在清单中重复出现",
            )
        seen_ids.add(spec.layer_id)
        layers.append(spec)

    if errors:
        raise GuardRequestError(
            "E_INVALID_INPUT",
            errors,
            "清单存在缺失或非法字段，已拒绝校验且不生成准入结论",
        )

    target_version = str(raw.get("target_version") or raw.get("version") or "unknown")
    version_sequence = raw.get("version_sequence")
    if version_sequence is not None and (
        not isinstance(version_sequence, int) or isinstance(version_sequence, bool)
    ):
        raise GuardRequestError(
            "E_INVALID_INPUT",
            [
                {
                    "layer_id": None,
                    "field": "version_sequence",
                    "message": "version_sequence 必须是整数",
                }
            ],
            "制品版本字段非法",
        )
    algorithm = str(raw.get("fingerprint_algorithm") or "sha256").lower()
    if algorithm != "sha256":
        raise GuardRequestError(
            "E_INVALID_INPUT",
            [
                {
                    "layer_id": None,
                    "field": "fingerprint_algorithm",
                    "message": f"仅支持 sha256，收到 {algorithm}",
                }
            ],
            "不支持的指纹算法",
        )
    return Manifest(
        path=manifest_path,
        artifact=str(raw.get("artifact") or "chem-experiment-step-model"),
        target_version=target_version,
        version_sequence=int(version_sequence) if version_sequence is not None else 0,
        fingerprint_algorithm=algorithm,
        layers=tuple(layers),
        raw=raw,
    )


def _entry_from_dict(raw_entry: Any, index: int, errors: list[dict[str, Any]]) -> CacheEntry | None:
    if not isinstance(raw_entry, dict):
        _error(
            errors,
            layer_id=f"#{index}",
            field_name="cache.entries[]",
            code="E_INVALID_CACHE_ENTRY",
            message=f"缓存条目 {index + 1} 不是对象",
        )
        return None
    layer_id = raw_entry.get("layer_id") or raw_entry.get("id")
    if not isinstance(layer_id, str) or not layer_id.strip():
        _error(
            errors,
            layer_id=None,
            field_name="layer_id",
            code="E_MISSING_CACHE_LAYER_ID",
            message=f"缓存条目 {index + 1} 缺少 layer_id",
        )
        return None
    length = raw_entry.get("length")
    if length is not None and (not isinstance(length, int) or isinstance(length, bool) or length <= 0):
        _error(
            errors,
            layer_id=layer_id,
            field_name="length",
            code="E_INVALID_CACHE_LENGTH",
            message=f"缓存层 {layer_id} 的 length 非法: {length!r}",
        )
        length_value = None
    else:
        length_value = length
    fingerprint = raw_entry.get("fingerprint")
    normalized = normalize_fingerprint(fingerprint) if fingerprint is not None else None
    if fingerprint is not None and normalized is None:
        _error(
            errors,
            layer_id=layer_id,
            field_name="fingerprint",
            code="E_INVALID_CACHE_FINGERPRINT",
            message=f"缓存层 {layer_id} 的指纹格式非法",
        )
    return CacheEntry(
        layer_id=layer_id.strip(),
        length=length_value,
        fingerprint=normalized,
        path=raw_entry.get("path") if isinstance(raw_entry.get("path"), str) else None,
        source_version=(
            str(raw_entry["source_version"])
            if isinstance(raw_entry.get("source_version"), str)
            else None
        ),
        present=bool(raw_entry.get("present", True)),
        raw=raw_entry,
    )


def load_cache_state(path: str | Path) -> CacheState:
    cache_path = Path(path)
    try:
        raw = load_json(cache_path)
    except (OSError, ValueError) as exc:
        raise GuardRequestError(
            "E_CACHE_STATE_INVALID",
            [{"layer_id": None, "field": "<cache>", "message": f"无法读取缓存状态: {exc}"}],
            "终端缓存状态无法解析",
        ) from exc
    if not isinstance(raw, dict):
        raise GuardRequestError(
            "E_CACHE_STATE_INVALID",
            [{"layer_id": None, "field": "<root>", "message": "缓存状态根对象必须是 JSON 对象"}],
            "终端缓存状态格式错误",
        )

    errors: list[dict[str, Any]] = []
    entries: list[CacheEntry] = []
    raw_entries = raw.get("entries")
    if isinstance(raw_entries, list):
        entries.extend(
            entry
            for index, item in enumerate(raw_entries)
            if (entry := _entry_from_dict(item, index, errors)) is not None
        )

    raw_layers = raw.get("layers")
    if isinstance(raw_layers, dict):
        for layer_id, item in raw_layers.items():
            if item is None or item is False:
                entries.append(CacheEntry(layer_id=str(layer_id), length=None, fingerprint=None, present=False))
            elif isinstance(item, list):
                for index, child in enumerate(item):
                    if isinstance(child, dict):
                        child.setdefault("layer_id", layer_id)
                    entry = _entry_from_dict(child, len(entries) + index, errors)
                    if entry is not None:
                        entries.append(entry)
            elif isinstance(item, dict):
                item.setdefault("layer_id", layer_id)
                entry = _entry_from_dict(item, len(entries), errors)
                if entry is not None:
                    entries.append(entry)
            else:
                _error(
                    errors,
                    layer_id=str(layer_id),
                    field_name="layers",
                    code="E_INVALID_CACHE_LAYER",
                    message=f"缓存层 {layer_id} 的状态必须是对象或数组",
                )
    elif raw_layers is not None and not isinstance(raw_layers, list):
        _error(
            errors,
            layer_id=None,
            field_name="layers",
            code="E_INVALID_CACHE_LAYERS",
            message="缓存 layers 必须是对象或数组",
        )

    if errors:
        raise GuardRequestError(
            "E_CACHE_STATE_INVALID", errors, "终端缓存状态存在非法字段"
        )
    return CacheState(
        path=cache_path,
        terminal_id=str(raw.get("terminal_id") or cache_path.parent.name),
        terminal_name=(
            str(raw["terminal_name"]) if isinstance(raw.get("terminal_name"), str) else None
        ),
        entries=entries,
        raw=raw,
    )


def load_history(path: str | Path) -> History:
    history_path = Path(path)
    try:
        raw = load_json(history_path)
    except (OSError, ValueError) as exc:
        raise GuardRequestError(
            "E_HISTORY_INVALID",
            [{"layer_id": None, "field": "<history>", "message": f"无法读取历史版本: {exc}"}],
            "历史版本覆盖清单无法解析",
        ) from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("versions"), list):
        raise GuardRequestError(
            "E_HISTORY_INVALID",
            [
                {
                    "layer_id": None,
                    "field": "versions",
                    "message": "历史清单必须包含 versions 数组",
                }
            ],
            "历史版本覆盖清单格式错误",
        )

    errors: list[dict[str, Any]] = []
    versions: list[HistoryVersion] = []
    for version_index, raw_version in enumerate(raw["versions"]):
        if not isinstance(raw_version, dict):
            _error(
                errors,
                layer_id=None,
                field_name="versions[]",
                code="E_INVALID_HISTORY_VERSION",
                message=f"第 {version_index + 1} 个历史版本不是对象",
            )
            continue
        version = raw_version.get("version")
        if not isinstance(version, str) or not version.strip():
            _error(
                errors,
                layer_id=None,
                field_name="version",
                code="E_MISSING_HISTORY_VERSION",
                message=f"第 {version_index + 1} 个历史版本缺少版本号",
            )
            continue
        raw_layers = raw_version.get("layers")
        if not isinstance(raw_layers, list):
            _error(
                errors,
                layer_id=version,
                field_name="layers",
                code="E_MISSING_HISTORY_LAYERS",
                message=f"历史版本 {version} 缺少 layers 覆盖清单",
            )
            continue
        layer_specs: list[LayerSpec] = []
        for layer_index, raw_layer in enumerate(raw_layers):
            spec = parse_layer_spec(
                raw_layer,
                layer_index,
                errors,
                require_dependencies=False,
                context=f"历史版本 {version}",
            )
            if spec is not None:
                layer_specs.append(spec)
        sequence = raw_version.get("sequence", version_index)
        if not isinstance(sequence, int) or isinstance(sequence, bool):
            _error(
                errors,
                layer_id=version,
                field_name="sequence",
                code="E_INVALID_VERSION_SEQUENCE",
                message=f"历史版本 {version} 的 sequence 必须是整数",
            )
            sequence = version_index
        missing = raw_version.get("missing_layer_ids", [])
        if not isinstance(missing, list) or not all(isinstance(item, str) for item in missing):
            _error(
                errors,
                layer_id=version,
                field_name="missing_layer_ids",
                code="E_INVALID_MISSING_IDS",
                message=f"历史版本 {version} 的 missing_layer_ids 必须是字符串数组",
            )
            missing = []
        versions.append(
            HistoryVersion(
                version=version,
                sequence=int(sequence),
                released_at=raw_version.get("released_at")
                if isinstance(raw_version.get("released_at"), str)
                else None,
                complete=bool(raw_version.get("complete", True)),
                layers=tuple(layer_specs),
                missing_layer_ids=tuple(missing),
                note=raw_version.get("note") if isinstance(raw_version.get("note"), str) else None,
            )
        )
    if errors:
        raise GuardRequestError("E_HISTORY_INVALID", errors, "历史版本清单字段非法")
    return History(path=history_path, versions=tuple(versions), raw=raw)


def load_classroom_event(path: str | Path) -> ClassroomEvent:
    event_path = Path(path)
    try:
        raw = load_json(event_path)
    except (OSError, ValueError) as exc:
        raise GuardRequestError(
            "E_EVENT_INVALID",
            [{"layer_id": None, "field": "<event>", "message": f"无法读取课堂事件: {exc}"}],
            "课堂事件推送无法解析",
        ) from exc
    if not isinstance(raw, dict):
        raise GuardRequestError(
            "E_EVENT_INVALID",
            [{"layer_id": None, "field": "<root>", "message": "课堂事件根对象必须是 JSON 对象"}],
            "课堂事件格式错误",
        )
    expected = raw.get("expected_version")
    if not isinstance(expected, str) or not expected.strip():
        raise GuardRequestError(
            "E_EVENT_INVALID",
            [
                {
                    "layer_id": None,
                    "field": "expected_version",
                    "message": "课堂事件缺少 expected_version",
                }
            ],
            "课堂事件缺少期望版本",
        )
    sequence = raw.get("expected_sequence")
    if sequence is not None and (not isinstance(sequence, int) or isinstance(sequence, bool)):
        sequence = None
    return ClassroomEvent(
        path=event_path,
        event_id=raw.get("event_id") if isinstance(raw.get("event_id"), str) else None,
        expected_version=expected.strip(),
        expected_sequence=int(sequence) if sequence is not None else None,
        raw=raw,
    )
