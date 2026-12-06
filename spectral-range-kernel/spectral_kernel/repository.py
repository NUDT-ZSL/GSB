"""Loading and validation of the local block-volume image and request files."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import InputBundleError, RequestValidationError

LAYOUT_CANDIDATES = ("volume_layout.json", "layout.json", "block_volume_layout.json")
RECORDS_CANDIDATES = (
    "version_records.jsonl",
    "key_version_records.jsonl",
    "versions.jsonl",
)
CHECKSUMS_CANDIDATES = (
    "checksums.json",
    "block_checksums.json",
    "checksum_manifest.json",
)
CORRUPTION_CANDIDATES = (
    "corruption_injections.json",
    "corruption.json",
    "injection_points.json",
)
REFERENCE_CANDIDATES = ("reference_reads.json", "reference.json")
EXPECTED_CANDIDATES = ("expected_acceptance.json", "expected.json")


@dataclass(frozen=True)
class BlockLayout:
    block_id: str
    path: Path
    relative_path: str
    sample_id: str
    instrument_id: str | None
    version: int
    revision: str
    segment_id: str
    copy_role: str
    replica_of: str | None
    key_start: int
    key_end: int
    entry_count: int


@dataclass(frozen=True)
class VersionRecord:
    sample_id: str
    wavelength_key: int
    version: int
    block_id: str
    tombstone: bool
    revision: str | None = None
    record_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass
class ImageBundle:
    root: Path
    layout: dict[str, Any]
    blocks: dict[str, BlockLayout]
    records: list[VersionRecord]
    checksums: dict[str, dict[str, Any]]
    corruption_points: list[dict[str, Any]]
    coverage: list[dict[str, Any]]

    def block_path(self, block_id: str) -> Path | None:
        block = self.blocks.get(block_id)
        return block.path if block else None

    def corruption_for(self, block_id: str) -> dict[str, Any] | None:
        for point in self.corruption_points:
            if point.get("block_id") == block_id:
                return point
        return None


@dataclass(frozen=True)
class LoadedRequest:
    ordinal: int
    line_number: int
    data: dict[str, Any]


@dataclass(frozen=True)
class RequestParseError:
    ordinal: int
    line_number: int
    message: str
    raw_line: str


@dataclass
class RequestFile:
    path: Path
    requests: list[LoadedRequest]
    parse_errors: list[RequestParseError]


def _first_existing(directory: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _load_json(path: Path, error_code: str) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise InputBundleError(
            f"JSON 文件解析失败 {path}: {exc.msg} at line {exc.lineno}",
            code=error_code,
        ) from exc
    except OSError as exc:
        raise InputBundleError(f"无法读取 JSON 文件 {path}: {exc}", code=error_code) from exc


def _require_object(value: Any, description: str, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InputBundleError(f"{description} 必须是 JSON 对象", code=code)
    return value


def _as_int(value: Any, description: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        else:
            raise InputBundleError(f"{description} 必须是整数", code="E_LAYOUT_FIELD_TYPE")
    if minimum is not None and value < minimum:
        raise InputBundleError(f"{description} 不能小于 {minimum}", code="E_LAYOUT_FIELD_VALUE")
    return value


def load_image_bundle(image_dir: str | Path) -> ImageBundle:
    root = Path(image_dir).expanduser().resolve()
    if not root.is_dir():
        raise InputBundleError(f"映像目录不存在或不是目录: {root}", code="E_IMAGE_DIR_MISSING")

    layout_path = _first_existing(root, LAYOUT_CANDIDATES)
    if layout_path is None:
        raise InputBundleError(
            f"未找到块卷布局文件，期望之一: {', '.join(LAYOUT_CANDIDATES)}",
            code="E_LAYOUT_MISSING",
        )
    layout = _require_object(_load_json(layout_path, "E_LAYOUT_PARSE"), "块卷布局", "E_LAYOUT_TYPE")
    raw_blocks = layout.get("blocks")
    if not isinstance(raw_blocks, list) or not raw_blocks:
        raise InputBundleError("布局文件必须包含非空 blocks 数组", code="E_LAYOUT_BLOCKS")

    blocks: dict[str, BlockLayout] = {}
    for index, raw_block in enumerate(raw_blocks):
        block = _require_object(raw_block, f"布局 blocks[{index}]", "E_LAYOUT_BLOCK_TYPE")
        block_id = str(block.get("block_id") or "").strip()
        if not block_id:
            raise InputBundleError(f"blocks[{index}] 缺少 block_id", code="E_LAYOUT_BLOCK_ID")
        relative_path = str(block.get("path") or f"blocks/{block_id}.blk")
        block_path = (root / relative_path).resolve()
        try:
            block_path.relative_to(root)
        except ValueError as exc:
            raise InputBundleError(
                f"块路径越出映像目录: {relative_path}", code="E_LAYOUT_PATH_TRAVERSAL"
            ) from exc
        if block_id in blocks:
            raise InputBundleError(f"块编号重复: {block_id}", code="E_LAYOUT_DUPLICATE_BLOCK")
        blocks[block_id] = BlockLayout(
            block_id=block_id,
            path=block_path,
            relative_path=relative_path,
            sample_id=str(block.get("sample_id") or ""),
            instrument_id=block.get("instrument_id") and str(block["instrument_id"]),
            version=_as_int(block.get("version"), f"block {block_id} version", minimum=0),
            revision=str(block.get("revision") or ""),
            segment_id=str(block.get("segment_id") or f"segment-{block_id}"),
            copy_role=str(block.get("copy_role") or "primary"),
            replica_of=(str(block["replica_of"]) if block.get("replica_of") else None),
            key_start=_as_int(block.get("key_start"), f"block {block_id} key_start"),
            key_end=_as_int(block.get("key_end"), f"block {block_id} key_end"),
            entry_count=_as_int(block.get("entry_count", 0), f"block {block_id} entry_count", minimum=0),
        )

    records_path = _first_existing(root, RECORDS_CANDIDATES)
    if records_path is None:
        raise InputBundleError(
            f"未找到键值版本记录文件，期望之一: {', '.join(RECORDS_CANDIDATES)}",
            code="E_RECORDS_MISSING",
        )
    records: list[VersionRecord] = []
    try:
        with records_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    raw_record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise InputBundleError(
                        f"版本记录第 {line_number} 行 JSON 无效: {exc.msg}",
                        code="E_RECORDS_PARSE",
                    ) from exc
                record = _require_object(
                    raw_record, f"版本记录第 {line_number} 行", "E_RECORD_TYPE"
                )
                for field in ("sample_id", "wavelength_key", "version", "block_id"):
                    if field not in record:
                        raise InputBundleError(
                            f"版本记录第 {line_number} 行缺少字段 {field}",
                            code="E_RECORD_FIELDS",
                        )
                key = _as_int(record["wavelength_key"], f"记录第 {line_number} 行 wavelength_key")
                version = _as_int(record["version"], f"记录第 {line_number} 行 version", minimum=0)
                tombstone_value = record.get("tombstone", False)
                if not isinstance(tombstone_value, bool):
                    raise InputBundleError(
                        f"记录第 {line_number} 行 tombstone 必须是布尔值",
                        code="E_RECORD_TOMBSTONE",
                    )
                block_id = str(record["block_id"])
                if block_id not in blocks:
                    raise InputBundleError(
                        f"记录第 {line_number} 行引用未知块 {block_id}",
                        code="E_RECORD_UNKNOWN_BLOCK",
                    )
                records.append(
                    VersionRecord(
                        sample_id=str(record["sample_id"]),
                        wavelength_key=key,
                        version=version,
                        block_id=block_id,
                        tombstone=tombstone_value,
                        revision=(str(record["revision"]) if record.get("revision") else None),
                        record_id=(str(record["record_id"]) if record.get("record_id") else None),
                        raw=record,
                    )
                )
    except OSError as exc:
        raise InputBundleError(f"无法读取版本记录 {records_path}: {exc}", code="E_RECORDS_READ") from exc

    checksums_path = _first_existing(root, CHECKSUMS_CANDIDATES)
    if checksums_path is None:
        raise InputBundleError(
            f"未找到块校验清单，期望之一: {', '.join(CHECKSUMS_CANDIDATES)}",
            code="E_CHECKSUMS_MISSING",
        )
    checksum_raw = _load_json(checksums_path, "E_CHECKSUMS_PARSE")
    if isinstance(checksum_raw, dict) and isinstance(checksum_raw.get("blocks"), dict):
        checksum_entries = checksum_raw["blocks"]
    elif isinstance(checksum_raw, dict):
        checksum_entries = checksum_raw
    else:
        raise InputBundleError("块校验清单必须是 JSON 对象", code="E_CHECKSUMS_TYPE")
    checksums: dict[str, dict[str, Any]] = {}
    for block_id, entry in checksum_entries.items():
        if isinstance(entry, str):
            checksums[str(block_id)] = {"sha256": entry}
        elif isinstance(entry, dict):
            digest = entry.get("sha256") or entry.get("digest") or entry.get("checksum")
            if not digest:
                raise InputBundleError(f"校验清单缺少 sha256: {block_id}", code="E_CHECKSUM_FIELD")
            checksums[str(block_id)] = dict(entry)
            checksums[str(block_id)]["sha256"] = str(digest)
        else:
            raise InputBundleError(f"校验清单项格式无效: {block_id}", code="E_CHECKSUM_ENTRY")

    corruption_points: list[dict[str, Any]] = []
    corruption_path = _first_existing(root, CORRUPTION_CANDIDATES)
    if corruption_path is not None:
        corruption_raw = _load_json(corruption_path, "E_CORRUPTION_PARSE")
        if isinstance(corruption_raw, dict):
            corruption_points = corruption_raw.get("injections", [])
        elif isinstance(corruption_raw, list):
            corruption_points = corruption_raw
        if not isinstance(corruption_points, list):
            raise InputBundleError("损坏注入点必须是数组", code="E_CORRUPTION_TYPE")
        for point in corruption_points:
            _require_object(point, "损坏注入点", "E_CORRUPTION_POINT")
            if not point.get("block_id"):
                raise InputBundleError("损坏注入点缺少 block_id", code="E_CORRUPTION_BLOCK")

    coverage = layout.get("version_coverage") or layout.get("coverage") or []
    if not isinstance(coverage, list):
        raise InputBundleError("布局中的 version_coverage 必须是数组", code="E_LAYOUT_COVERAGE")

    return ImageBundle(
        root=root,
        layout=layout,
        blocks=blocks,
        records=records,
        checksums=checksums,
        corruption_points=corruption_points,
        coverage=coverage,
    )


def normalize_key_value(value: Any, field_name: str) -> int:
    if isinstance(value, bool):
        raise RequestValidationError(f"{field_name} 不能是布尔值", code="E_INVALID_REQUEST_KEY")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            try:
                number = float(text)
            except ValueError as exc:
                raise RequestValidationError(
                    f"{field_name} 不是有效整数波长键: {value!r}", code="E_INVALID_REQUEST_KEY"
                ) from exc
            if not number.is_integer():
                raise RequestValidationError(
                    f"{field_name} 必须是整数波长键: {value!r}", code="E_INVALID_REQUEST_KEY"
                )
            return int(number)
    raise RequestValidationError(f"{field_name} 必须是整数波长键", code="E_INVALID_REQUEST_KEY")


def normalize_request(data: dict[str, Any], ordinal: int) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RequestValidationError(f"第 {ordinal} 个请求必须是 JSON 对象", code="E_INVALID_REQUEST")
    request_id = data.get("request_id") or data.get("id")
    if not isinstance(request_id, str) or not request_id.strip():
        raise RequestValidationError(
            f"第 {ordinal} 个请求缺少非空 request_id", code="E_INVALID_REQUEST_ID"
        )
    sample_id = data.get("sample_id")
    if not isinstance(sample_id, str) or not sample_id.strip():
        raise RequestValidationError(
            f"请求 {request_id} 缺少非空 sample_id", code="E_INVALID_SAMPLE_ID"
        )

    start_value = data.get("start_key", data.get("start_wavelength_nm", data.get("start")))
    end_value = data.get("end_key", data.get("end_wavelength_nm", data.get("end")))
    if start_value is None or end_value is None:
        raise RequestValidationError(
            f"请求 {request_id} 必须提供 start_key/end_key 或 start_wavelength_nm/end_wavelength_nm",
            code="E_INVALID_RANGE",
        )
    start_key = normalize_key_value(start_value, "start_key")
    end_key = normalize_key_value(end_value, "end_key")
    if start_key > end_key:
        raise RequestValidationError(
            f"请求 {request_id} 的闭区间反向: {start_key} > {end_key}",
            code="E_INVALID_RANGE_ORDER",
        )
    if start_key < 0 or end_key < 0:
        raise RequestValidationError(
            f"请求 {request_id} 的波长键不能为负", code="E_INVALID_RANGE_NEGATIVE"
        )

    version_value = data.get("version", data.get("target_version", "latest"))
    if version_value is None or version_value == "latest":
        requested_version: int | None = None
    elif isinstance(version_value, bool):
        raise RequestValidationError(f"请求 {request_id} 的 version 无效", code="E_INVALID_VERSION")
    elif isinstance(version_value, int):
        requested_version = version_value
    elif isinstance(version_value, str) and version_value.strip().isdigit():
        requested_version = int(version_value.strip())
    else:
        raise RequestValidationError(
            f"请求 {request_id} 的 version 必须是整数或 'latest'", code="E_INVALID_VERSION"
        )
    if requested_version is not None and requested_version < 0:
        raise RequestValidationError(f"请求 {request_id} 的 version 不能为负", code="E_INVALID_VERSION")

    normalized = dict(data)
    normalized.update(
        {
            "request_id": request_id.strip(),
            "sample_id": sample_id.strip(),
            "start_key": start_key,
            "end_key": end_key,
            "requested_version": requested_version,
        }
    )
    normalized.pop("start_wavelength_nm", None)
    normalized.pop("end_wavelength_nm", None)
    return normalized


def load_request_file(path: str | Path) -> RequestFile:
    request_path = Path(path).expanduser().resolve()
    if not request_path.is_file():
        raise InputBundleError(f"请求文件不存在或不是文件: {request_path}", code="E_REQUEST_FILE_MISSING")

    suffix = request_path.suffix.lower()
    requests: list[LoadedRequest] = []
    parse_errors: list[RequestParseError] = []

    if suffix == ".json":
        raw = _load_json(request_path, "E_REQUEST_FILE_PARSE")
        if isinstance(raw, dict) and isinstance(raw.get("requests"), list):
            raw_items = raw["requests"]
        elif isinstance(raw, list):
            raw_items = raw
        else:
            raise InputBundleError("请求 JSON 必须是数组或包含 requests 数组的对象", code="E_REQUEST_FILE_TYPE")
        for index, item in enumerate(raw_items, start=1):
            requests.append(LoadedRequest(ordinal=index, line_number=index, data=item))
        return RequestFile(request_path, requests, parse_errors)

    try:
        with request_path.open("r", encoding="utf-8") as handle:
            ordinal = 0
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                ordinal += 1
                try:
                    data = json.loads(line)
                except json.JSONDecodeError as exc:
                    parse_errors.append(
                        RequestParseError(
                            ordinal=ordinal,
                            line_number=line_number,
                            message=f"JSON 无效: {exc.msg} at column {exc.colno}",
                            raw_line=line.rstrip("\n"),
                        )
                    )
                    continue
                requests.append(LoadedRequest(ordinal=ordinal, line_number=line_number, data=data))
    except OSError as exc:
        raise InputBundleError(f"无法读取请求文件 {request_path}: {exc}", code="E_REQUEST_FILE_READ") from exc

    return RequestFile(request_path, requests, parse_errors)


def load_optional_json(root: Path, candidates: tuple[str, ...]) -> dict[str, Any] | list[Any] | None:
    path = _first_existing(root, candidates)
    if path is None:
        return None
    return _load_json(path, "E_REFERENCE_PARSE")
