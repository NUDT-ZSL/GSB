from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .errors import BusinessError, warning


COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "id": (
        "id",
        "candidate_id",
        "molecule_id",
        "compound_id",
        "mol_id",
        "name",
        "编号",
        "分子编号",
        "化合物编号",
        "分子名称",
    ),
    "smiles": (
        "smiles",
        "smile",
        "canonical_smiles",
        "normalized_smiles",
        "smiles_raw",
        "structure",
        "structure_smiles",
        "分子结构",
        "指纹",
    ),
    "target": (
        "target",
        "target_value",
        "y",
        "value",
        "label",
        "activity",
        "activity_pic50",
        "activity_score",
        "activity_value",
        "bioactivity",
        "potency",
        "measured_activity",
        "pic50",
        "目标值",
        "活性",
        "活性值",
        "实测值",
    ),
    "split": (
        "split",
        "dataset_split",
        "partition",
        "set",
        "data_split",
        "划分",
        "数据划分",
    ),
    "active": (
        "active",
        "is_active",
        "activity_class",
        "high_activity",
        "高活性",
        "是否高活性",
    ),
}


@dataclass
class Record:
    source_index: int
    record_id: str
    smiles: str
    target_raw: Any = None
    target: float | None = None
    split_raw: Any = None
    split: str | None = None
    active_raw: Any = None
    active: bool | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    row_errors: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Dataset:
    path: Path
    role: str
    records: list[Record]
    columns: dict[str, str | None]
    warnings: list[dict[str, Any]] = field(default_factory=list)
    sha256: str = ""
    header: list[str] = field(default_factory=list)

    def to_metadata(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "path": str(self.path),
            "sha256": self.sha256,
            "row_count": len(self.records),
            "resolved_columns": self.columns,
            "warning_count": len(self.warnings),
        }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def combined_fingerprint(parts: Iterable[dict[str, Any]]) -> str:
    payload = json.dumps(
        list(parts), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _normalise_header(name: str) -> str:
    return re.sub(r"\s+", " ", str(name).strip()).lower()


def _resolve_columns(header: list[str]) -> dict[str, str | None]:
    normalised = {_normalise_header(name): name for name in header}
    resolved: dict[str, str | None] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        match = None
        for alias in aliases:
            candidate = _normalise_header(alias)
            if candidate in normalised:
                match = normalised[candidate]
                break
        resolved[canonical] = match
    return resolved


def _read_json_records(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    payload = json.loads(text)
    if isinstance(payload, dict):
        for key in ("data", "records", "molecules", "candidates", "labels", "rows"):
            if key in payload and isinstance(payload[key], list):
                payload = payload[key]
                break
        else:
            raise BusinessError(
                "E_SCHEMA_INVALID",
                "JSON 对象中未找到 data/records/molecules/candidates/labels 数组。",
            )
    if not isinstance(payload, list):
        raise BusinessError("E_SCHEMA_INVALID", "JSON 顶层必须是记录数组或包含记录数组的对象。")
    records: list[dict[str, Any]] = []
    for item in payload:
        if isinstance(item, str):
            records.append({"smiles": item})
        elif isinstance(item, dict):
            records.append(item)
        else:
            raise BusinessError("E_SCHEMA_INVALID", "JSON 记录必须是对象或 SMILES 字符串。")
    if not records:
        return [], []
    header = list(records[0].keys())
    for record in records[1:]:
        for key in record.keys():
            if key not in header:
                header.append(key)
    return records, header


def _sniff_delimiter(text: str) -> str:
    non_empty = [line for line in text.splitlines() if line.strip()]
    if not non_empty:
        return ","
    first = non_empty[0]
    counts = {",": first.count(","), "\t": first.count("\t"), ";": first.count(";")}
    delimiter = max(counts, key=counts.get)
    return delimiter if counts[delimiter] > 0 else ","


def _read_delimited_records(path: Path, text: str) -> tuple[list[dict[str, Any]], list[str]]:
    if not text.strip():
        return [], []
    delimiter = "\t" if path.suffix.lower() == ".tsv" else _sniff_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if reader.fieldnames is None:
        return [], []
    header = [str(name).strip() for name in reader.fieldnames]
    rows: list[dict[str, Any]] = []
    for raw in reader:
        if raw is None:
            continue
        values = {(key or "").strip(): value for key, value in raw.items()}
        if not any(str(value or "").strip() for value in values.values()):
            continue
        rows.append(values)
    return rows, header


def _read_smi_records(path: Path, text: str) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        tokens = stripped.split()
        row: dict[str, Any] = {"smiles": tokens[0]}
        if len(tokens) > 1:
            row["id"] = tokens[1]
        if len(tokens) > 2:
            row["target"] = tokens[2]
        rows.append(row)
    return rows, ["smiles", "id", "target"]


def _parse_optional_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "active", "高活性", "是"}:
        return True
    if text in {"0", "false", "no", "n", "inactive", "非高活性", "否"}:
        return False
    return None


def canonical_split_name(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if text in {"train", "training", "训练", "训练集"}:
        return "train"
    if text in {"validation", "valid", "val", "验证", "验证集"}:
        return "validation"
    if text in {"holdout", "hold_out", "test", "testing", "留出", "留出集", "测试集"}:
        return "holdout"
    return None


def read_dataset(path: str | Path, role: str, require_smiles: bool = True) -> Dataset:
    path = Path(path)
    if not path.exists():
        raise BusinessError(
            "E_EMPTY_FILE",
            f"{role} 文件不存在：{path}",
            details={"path": str(path), "role": role},
        )
    if path.stat().st_size == 0:
        role_codes = {
            "candidates": ("E_EMPTY_CANDIDATE_LIBRARY", "候选库文件为空。"),
            "labeled": ("E_EMPTY_LABELED_SET", "标注集文件为空。"),
            "validation": ("E_EMPTY_VALIDATION_LIBRARY", "独立校验集文件为空。"),
        }
        code, message = role_codes.get(role, ("E_EMPTY_FILE", f"{role} 文件为空。"))
        raise BusinessError(
            code,
            f"{message} 路径：{path}",
            details={"path": str(path), "role": role, "cause": "zero_byte_file"},
        )

    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt", ".tab"}:
        text = path.read_text(encoding="utf-8-sig")
        rows, header = _read_delimited_records(path, text)
    elif suffix in {".smi", ".smiles"}:
        text = path.read_text(encoding="utf-8-sig")
        rows, header = _read_smi_records(path, text)
    elif suffix in {".json", ".jsonl", ".ndjson"}:
        if suffix in {".jsonl", ".ndjson"}:
            rows = []
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if line.strip():
                    item = json.loads(line)
                    rows.append(item if isinstance(item, dict) else {"smiles": item})
            header = list(rows[0].keys()) if rows else []
        else:
            rows, header = _read_json_records(path)
    else:
        text = path.read_text(encoding="utf-8-sig")
        try:
            rows, header = _read_json_records(path) if text.lstrip().startswith(("{", "[")) else _read_delimited_records(path, text)
        except (json.JSONDecodeError, BusinessError, ValueError):
            rows, header = _read_delimited_records(path, text)

    columns = _resolve_columns(header)
    if require_smiles and columns.get("smiles") is None:
        raise BusinessError(
            "E_SCHEMA_INVALID",
            f"{role} 未找到 SMILES 列。识别到的表头：{header}",
            details={"role": role, "header": header},
        )
    if role in {"labeled", "validation"} and columns.get("target") is None and columns.get("active") is None:
        raise BusinessError(
            "E_SCHEMA_INVALID",
            f"{role} 未找到目标值列（target/activity/pIC50）或高活性标签列。",
            details={"role": role, "header": header},
        )

    records: list[Record] = []
    warnings: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}
    for index, row in enumerate(rows):
        id_value = row.get(columns.get("id") or "", "")
        base_id = str(id_value).strip() if id_value is not None else ""
        if not base_id:
            base_id = f"mol_{index + 1:04d}"
        seen_ids[base_id] = seen_ids.get(base_id, 0) + 1
        record_id = base_id
        if seen_ids[base_id] > 1:
            record_id = f"{base_id}__dup{seen_ids[base_id]}"
            warnings.append(
                warning(
                    "E_DUPLICATE_ID",
                    f"发现重复编号 {base_id}，已改为 {record_id} 以保证结果可追溯。",
                    source_index=index + 1,
                    original_id=base_id,
                    assigned_id=record_id,
                )
            )
        smiles_value = row.get(columns.get("smiles") or "", "")
        smiles = "" if smiles_value is None else str(smiles_value).strip()
        target_raw = row.get(columns.get("target") or "", None) if columns.get("target") else None
        target = _parse_optional_float(target_raw)
        split_raw = row.get(columns.get("split") or "", None) if columns.get("split") else None
        split = canonical_split_name(split_raw)
        active_raw = row.get(columns.get("active") or "", None) if columns.get("active") else None
        active = _parse_optional_bool(active_raw)
        records.append(
            Record(
                source_index=index + 1,
                record_id=record_id,
                smiles=smiles,
                target_raw=target_raw,
                target=target,
                split_raw=split_raw,
                split=split,
                active_raw=active_raw,
                active=active,
                fields=row,
            )
        )

    return Dataset(
        path=path,
        role=role,
        records=records,
        columns=columns,
        warnings=warnings,
        sha256=sha256_file(path),
        header=header,
    )


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return [json_safe(item) for item in value.tolist()]
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    return value


def write_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(json_safe(payload), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def write_text(path: str | Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")


def write_csv(path: str | Path, rows: Iterable[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    materialised = list(rows)
    if fieldnames is None:
        if not materialised:
            fieldnames = []
        else:
            fieldnames = list(materialised[0].keys())
            for row in materialised[1:]:
                for key in row.keys():
                    if key not in fieldnames:
                        fieldnames.append(key)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in materialised:
            writer.writerow({key: _csv_cell(row.get(key)) for key in fieldnames})


def _csv_cell(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(json_safe(value), ensure_ascii=False, separators=(",", ":"))
    return value


def ensure_output_dir(path: str | Path) -> Path:
    output = Path(path)
    output.mkdir(parents=True, exist_ok=True)
    return output


def remove_known_outputs(output_dir: str | Path, names: Iterable[str]) -> None:
    output = Path(output_dir)
    if not output.exists():
        return
    for name in names:
        target = output / name
        if target.exists() and target.is_file():
            target.unlink()


def relative_or_absolute(path: Path) -> str:
    try:
        return os.path.relpath(path.resolve())
    except OSError:
        return str(path)

