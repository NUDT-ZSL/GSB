from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .model import MODEL_TENSOR_NAMES


@dataclass
class ShardIssue:
    code: str
    message: str
    shard_id: str | None = None
    group_id: str | None = None
    tensor_name: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload = {
            "code": self.code,
            "message": self.message,
            "shard_id": self.shard_id,
            "group_id": self.group_id,
            "tensor_name": self.tensor_name,
        }
        if self.details:
            payload["details"] = self.details
        return payload


@dataclass
class ReconstructedGroup:
    group_id: str
    batch_ids: list[str]
    component_ids: list[str]
    component_start: int
    component_end: int
    model_state: dict[str, np.ndarray] | None
    optimizer_state: dict[str, Any] | None
    required_shards: list[str]
    trusted: bool
    issues: list[ShardIssue] = field(default_factory=list)

    def scope(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "batch_ids": list(self.batch_ids),
            "component_start": int(self.component_start),
            "component_end": int(self.component_end),
            "component_count": len(self.component_ids),
            "component_ids": list(self.component_ids),
            "required_shards": list(self.required_shards),
            "trusted": bool(self.trusted),
        }


@dataclass
class ReconstructedArchive:
    manifest_path: Path
    groups: list[ReconstructedGroup]
    component_batches: list[dict[str, Any]]
    issues: list[ShardIssue]
    shard_ids: list[str]
    duplicate_shard_ids: list[str]
    missing_shard_ids: list[str]

    def id_to_group(self) -> dict[str, ReconstructedGroup]:
        mapping: dict[str, ReconstructedGroup] = {}
        for group in self.groups:
            for component_id in group.component_ids:
                mapping[component_id] = group
        return mapping

    def trusted_component_ids(self) -> list[str]:
        ids: list[str] = []
        for group in self.groups:
            if group.trusted:
                ids.extend(group.component_ids)
        return ids

    def untrusted_component_ids(self) -> list[str]:
        ids: list[str] = []
        for group in self.groups:
            if not group.trusted:
                ids.extend(group.component_ids)
        return ids

    def untrusted_batches(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for group in self.groups:
            if group.trusted:
                continue
            rows.append(
                {
                    **group.scope(),
                    "issues": [issue.as_dict() for issue in group.issues],
                }
            )
        return rows

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest": str(self.manifest_path),
            "shard_ids": list(self.shard_ids),
            "duplicate_shard_ids": list(self.duplicate_shard_ids),
            "missing_shard_ids": list(self.missing_shard_ids),
            "component_batches": self.component_batches,
            "groups": [
                {
                    **group.scope(),
                    "issues": [issue.as_dict() for issue in group.issues],
                }
                for group in self.groups
            ],
            "issues": [issue.as_dict() for issue in self.issues],
            "untrusted_batches": self.untrusted_batches(),
        }


def _descriptor_parts(descriptor: dict[str, Any]) -> list[dict[str, Any]]:
    return list(descriptor.get("parts", []))


def _read_part(
    base_dir: Path,
    part: dict[str, Any],
    tensor_name: str,
    shard_records: dict[str, list[dict[str, Any]]] | None = None,
) -> np.ndarray:
    path_value = part.get("path")
    if path_value is None and part.get("shard_id") is not None:
        shard_id = str(part["shard_id"])
        records = (shard_records or {}).get(shard_id, [])
        if records:
            path_value = records[0].get("path")
    if path_value is None:
        raise FileNotFoundError(f"part for {tensor_name} has no path")
    path = Path(path_value)
    if not path.is_absolute():
        path = base_dir / path
    if not path.exists():
        raise FileNotFoundError(str(path))
    suffix = path.suffix.lower()
    key = part.get("key", tensor_name)
    if suffix in {".npz", ".npy"}:
        loaded = np.load(path, allow_pickle=False)
        if isinstance(loaded, np.lib.npyio.NpzFile):
            with loaded:
                if key not in loaded.files:
                    raise KeyError(f"{path}: no array key {key!r}")
                array = np.asarray(loaded[key])
        else:
            array = np.asarray(loaded)
    elif suffix in {".pt", ".pth"}:
        import torch

        payload = torch.load(path, map_location="cpu", weights_only=False)
        if isinstance(payload, dict):
            if key not in payload:
                raise KeyError(f"{path}: no tensor key {key!r}")
            payload = payload[key]
        array = (
            payload.detach().cpu().numpy()
            if hasattr(payload, "detach")
            else np.asarray(payload)
        )
    elif suffix == ".bin":
        dtype = np.dtype(part.get("dtype", "float64"))
        offset = int(part.get("byte_offset", 0))
        count = int(part.get("byte_count", path.stat().st_size - offset))
        array = np.fromfile(path, dtype=dtype, count=count // dtype.itemsize, offset=offset)
    else:
        raise ValueError(f"{path}: unsupported shard part format")

    array = np.asarray(array).reshape(-1)
    expected = int(part.get("flat_length", array.size))
    if expected != array.size:
        raise ValueError(
            f"{path}:{key} has {array.size} values, manifest declares {expected}"
        )
    try:
        wanted_dtype = np.dtype(part.get("dtype", descriptor_dtype(part)))
    except TypeError:
        wanted_dtype = np.dtype("float64")
    return array.astype(wanted_dtype, copy=False)


def descriptor_dtype(descriptor: dict[str, Any]) -> str:
    return str(descriptor.get("dtype", "float64"))


def _reconstruct_descriptor(
    base_dir: Path,
    descriptor: dict[str, Any],
    tensor_name: str,
    required_shard_ids: list[str],
    shard_records: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[np.ndarray, list[ShardIssue]]:
    issues: list[ShardIssue] = []
    shape = tuple(int(part) for part in descriptor.get("shape", []))
    if not shape:
        raise ValueError(f"tensor {tensor_name} has no shape")
    flat_size = int(math.prod(shape))
    parts = _descriptor_parts(descriptor)
    if not parts:
        issues.append(
            ShardIssue(
                "tensor_without_parts",
                f"tensor {tensor_name} has no parts",
                tensor_name=tensor_name,
            )
        )
        return np.zeros(shape, dtype=descriptor_dtype(descriptor)), issues

    assembled = np.zeros(flat_size, dtype=descriptor_dtype(descriptor))
    coverage = np.zeros(flat_size, dtype=np.int8)
    for part_index, part in enumerate(parts):
        shard_id = str(part.get("shard_id", ""))
        if shard_id and shard_id not in required_shard_ids:
            required_shard_ids.append(shard_id)
        flat_start = int(part.get("flat_start", -1))
        flat_end = int(part.get("flat_end", -1))
        if flat_start < 0 or flat_end < flat_start or flat_end > flat_size:
            issues.append(
                ShardIssue(
                    "invalid_part_bounds",
                    f"tensor {tensor_name} part {part_index} has invalid bounds",
                    shard_id=shard_id or None,
                    tensor_name=tensor_name,
                    details={"flat_start": flat_start, "flat_end": flat_end, "size": flat_size},
                )
            )
            continue
        try:
            values = _read_part(
                base_dir, part, tensor_name, shard_records=shard_records
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as archive state
            issues.append(
                ShardIssue(
                    "part_read_error",
                    f"tensor {tensor_name} part {part_index}: {exc}",
                    shard_id=shard_id or None,
                    tensor_name=tensor_name,
                )
            )
            continue
        expected = flat_end - flat_start
        if values.size != expected:
            issues.append(
                ShardIssue(
                    "part_length_mismatch",
                    f"tensor {tensor_name} part {part_index} length {values.size} != {expected}",
                    shard_id=shard_id or None,
                    tensor_name=tensor_name,
                )
            )
            continue
        if np.any(coverage[flat_start:flat_end] != 0):
            issues.append(
                ShardIssue(
                    "overlapping_parts",
                    f"tensor {tensor_name} part {part_index} overlaps another part",
                    shard_id=shard_id or None,
                    tensor_name=tensor_name,
                    details={"flat_start": flat_start, "flat_end": flat_end},
                )
            )
            continue
        assembled[flat_start:flat_end] = values.astype(assembled.dtype, copy=False)
        coverage[flat_start:flat_end] = 1

    missing_positions = int(np.count_nonzero(coverage == 0))
    if missing_positions:
        missing_flat = np.flatnonzero(coverage == 0)
        issues.append(
            ShardIssue(
                "tensor_coverage_gap",
                f"tensor {tensor_name} has {missing_positions} uncovered values",
                tensor_name=tensor_name,
                details={
                    "missing_count": missing_positions,
                    "first_missing_flat_index": int(missing_flat[0]),
                },
            )
        )
    return assembled.reshape(shape), issues


def _collect_descriptor_shards(descriptor: dict[str, Any]) -> list[str]:
    return [
        str(part.get("shard_id"))
        for part in _descriptor_parts(descriptor)
        if part.get("shard_id") is not None
    ]


def _resolve_batches(
    manifest: dict[str, Any],
    group: dict[str, Any],
) -> tuple[list[str], list[str], int, int]:
    batch_rows = manifest.get("component_batches", [])
    if isinstance(batch_rows, dict):
        batch_rows = list(batch_rows.values())
    batch_by_id: dict[str, dict[str, Any]] = {}
    all_ids: list[str] = []
    for index, batch in enumerate(batch_rows):
        if not isinstance(batch, dict):
            continue
        batch_id = str(batch.get("batch_id", batch.get("id", f"batch-{index}")))
        batch_by_id[batch_id] = batch
        for raw_id in batch.get("component_ids", []):
            component_id = str(raw_id)
            if component_id not in all_ids:
                all_ids.append(component_id)

    group_batch_ids = [
        str(batch_id)
        for batch_id in group.get("batch_ids", group.get("batch_id", []))
        if str(batch_id) in batch_by_id
    ]
    if isinstance(group.get("batch_id"), str):
        group_batch_ids = [group["batch_id"]]
    elif isinstance(group.get("batch_ids"), list):
        group_batch_ids = [str(item) for item in group["batch_ids"]]

    if not group_batch_ids:
        group_batch_ids = list(batch_by_id)

    component_ids: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for batch_id in group_batch_ids:
        batch = batch_by_id[batch_id]
        ids = [str(item) for item in batch.get("component_ids", [])]
        if not ids and "component_start" in batch and "component_end" in batch:
            start = int(batch["component_start"])
            end = int(batch["component_end"])
            ids = all_ids[start:end]
        component_ids.extend(ids)
        if "component_start" in batch:
            starts.append(int(batch["component_start"]))
        if "component_end" in batch:
            ends.append(int(batch["component_end"]))
    if not component_ids and group.get("component_ids") is not None:
        component_ids = [str(item) for item in group["component_ids"]]
    if not component_ids and all_ids:
        component_ids = list(all_ids)
    start = min(starts) if starts else 0
    end = max(ends) if ends else len(component_ids)
    return group_batch_ids, component_ids, start, end


def _descriptor_mapping(payload: Any, fallback_label: str) -> dict[str, dict[str, Any]]:
    if isinstance(payload, dict):
        if all(isinstance(value, dict) and "parts" in value for value in payload.values()):
            return {str(name): value for name, value in payload.items()}
        for key in ("tensors", "model", "model_state_dict", "state_dict"):
            nested = payload.get(key)
            if isinstance(nested, dict):
                return _descriptor_mapping(nested, fallback_label)
        if "tensor_name" in payload and "parts" in payload:
            return {str(payload["tensor_name"]): payload}
    if isinstance(payload, list):
        result: dict[str, dict[str, Any]] = {}
        for item in payload:
            if isinstance(item, dict) and "tensor_name" in item:
                result[str(item["tensor_name"])] = item
        return result
    raise ValueError(f"{fallback_label}: malformed tensor descriptor mapping")


def _optimizer_descriptors(payload: Any) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    if not isinstance(payload, dict):
        return {}, {}
    descriptors: dict[str, dict[str, Any]] = {}
    tensor_payload = payload.get("tensors", {})
    if isinstance(tensor_payload, dict):
        for metric_name, descriptor in tensor_payload.items():
            if isinstance(descriptor, dict) and "parts" in descriptor:
                descriptors[str(metric_name)] = descriptor
    scalars: dict[str, Any] = {}
    state_payload = payload.get("state", payload)
    if not isinstance(state_payload, dict):
        return {}, {}
    for param_name, param_state in state_payload.items():
        name = str(param_name)
        if not isinstance(param_state, dict):
            continue
        scalars.setdefault(name, {})
        for field_name, value in param_state.items():
            metric_name = f"optimizer.{name}.{field_name}"
            if isinstance(value, dict) and "parts" in value:
                descriptors[metric_name] = value
            elif isinstance(value, (int, float, str, bool)) or value is None:
                scalars[name][field_name] = value
    return descriptors, scalars


def _load_group(
    manifest: dict[str, Any],
    group: dict[str, Any],
    index: int,
    base_dir: Path,
    shard_records: dict[str, list[dict[str, Any]]],
    duplicate_ids: set[str],
) -> ReconstructedGroup:
    group_id = str(group.get("group_id", group.get("id", f"group-{index}")))
    batch_ids, component_ids, component_start, component_end = _resolve_batches(
        manifest, group
    )
    required_shards = [str(item) for item in group.get("shards", []) if item is not None]
    issues: list[ShardIssue] = []

    model_payload = group.get(
        "model",
        group.get(
            "model_state_dict",
            manifest.get("model", manifest.get("model_state_dict", manifest.get("tensors", {}))),
        ),
    )
    optimizer_payload = group.get(
        "optimizer",
        group.get(
            "optimizer_state_dict",
            manifest.get("optimizer", manifest.get("optimizer_state_dict", {})),
        ),
    )

    try:
        model_descriptors = _descriptor_mapping(model_payload, f"{group_id}.model")
    except ValueError as exc:
        issues.append(ShardIssue("malformed_model_descriptors", str(exc), group_id=group_id))
        model_descriptors = {}
    optimizer_descriptors, optimizer_scalars = _optimizer_descriptors(optimizer_payload)

    for descriptor in list(model_descriptors.values()) + list(
        optimizer_descriptors.values()
    ):
        for shard_id in _collect_descriptor_shards(descriptor):
            if shard_id not in required_shards:
                required_shards.append(shard_id)

    critical_shard_issue = False
    for shard_id in required_shards:
        if shard_id in duplicate_ids:
            critical_shard_issue = True
            issues.append(
                ShardIssue(
                    "duplicate_shard_id",
                    f"shard id {shard_id!r} occurs more than once",
                    shard_id=shard_id,
                    group_id=group_id,
                )
            )
        elif shard_id not in shard_records:
            critical_shard_issue = True
            issues.append(
                ShardIssue(
                    "missing_shard",
                    f"shard id {shard_id!r} is referenced but not declared",
                    shard_id=shard_id,
                    group_id=group_id,
                )
            )
        else:
            record = shard_records[shard_id][0]
            relative = record.get("path")
            shard_path = Path(relative) if relative is not None else None
            if shard_path is not None and not shard_path.is_absolute():
                shard_path = base_dir / shard_path
            if shard_path is None or not shard_path.exists():
                critical_shard_issue = True
                issues.append(
                    ShardIssue(
                        "missing_shard_file",
                        f"shard {shard_id!r} has no readable file",
                        shard_id=shard_id,
                        group_id=group_id,
                    )
                )

    if critical_shard_issue:
        return ReconstructedGroup(
            group_id=group_id,
            batch_ids=batch_ids,
            component_ids=component_ids,
            component_start=component_start,
            component_end=component_end,
            model_state=None,
            optimizer_state=None,
            required_shards=required_shards,
            trusted=False,
            issues=issues,
        )

    model_state: dict[str, np.ndarray] = {}
    for tensor_name in MODEL_TENSOR_NAMES:
        descriptor = model_descriptors.get(tensor_name)
        if descriptor is None:
            issues.append(
                ShardIssue(
                    "missing_model_tensor",
                    f"model tensor {tensor_name!r} is absent",
                    group_id=group_id,
                    tensor_name=tensor_name,
                )
            )
            continue
        tensor, tensor_issues = _reconstruct_descriptor(
            base_dir,
            descriptor,
            tensor_name,
            required_shards,
            shard_records=shard_records,
        )
        issues.extend(
            ShardIssue(
                issue.code,
                issue.message,
                shard_id=issue.shard_id,
                group_id=group_id,
                tensor_name=issue.tensor_name,
                details=issue.details,
            )
            for issue in tensor_issues
        )
        model_state[tensor_name] = tensor

    optimizer_state: dict[str, Any] = {
        "state": {},
        "param_groups": list(optimizer_payload.get("param_groups", []))
        if isinstance(optimizer_payload, dict)
        else [],
    }
    for param_name, scalar_state in optimizer_scalars.items():
        optimizer_state["state"].setdefault(param_name, {}).update(scalar_state)
    for metric_name, descriptor in optimizer_descriptors.items():
        _, param_name, field_name = metric_name.split(".", 2)
        tensor, tensor_issues = _reconstruct_descriptor(
            base_dir,
            descriptor,
            metric_name,
            required_shards,
            shard_records=shard_records,
        )
        issues.extend(
            ShardIssue(
                issue.code,
                issue.message,
                shard_id=issue.shard_id,
                group_id=group_id,
                tensor_name=metric_name,
                details=issue.details,
            )
            for issue in tensor_issues
        )
        optimizer_state["state"].setdefault(param_name, {})[field_name] = tensor

    for param_name, model_tensor in model_state.items():
        param_state = optimizer_state["state"].get(param_name)
        if not isinstance(param_state, dict) or not param_state:
            issues.append(
                ShardIssue(
                    "missing_optimizer_state",
                    f"optimizer state for {param_name!r} is absent",
                    group_id=group_id,
                    tensor_name=param_name,
                )
            )
            continue
        for field_name, value in param_state.items():
            if not isinstance(value, np.ndarray):
                continue
            if value.shape != model_tensor.shape:
                issues.append(
                    ShardIssue(
                        "optimizer_shape_mismatch",
                        f"optimizer.{param_name}.{field_name} shape {value.shape} "
                        f"does not match model shape {model_tensor.shape}",
                        group_id=group_id,
                        tensor_name=f"optimizer.{param_name}.{field_name}",
                    )
                )

    trusted = not issues and set(MODEL_TENSOR_NAMES).issubset(model_state)
    return ReconstructedGroup(
        group_id=group_id,
        batch_ids=batch_ids,
        component_ids=component_ids,
        component_start=component_start,
        component_end=component_end,
        model_state=model_state if trusted else None,
        optimizer_state=optimizer_state if trusted else None,
        required_shards=required_shards,
        trusted=trusted,
        issues=issues,
    )


def load_archive(path: str | Path) -> ReconstructedArchive:
    manifest_path = Path(path)
    if manifest_path.is_dir():
        manifest_path = manifest_path / "manifest.json"
    base_dir = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    shard_records: dict[str, list[dict[str, Any]]] = {}
    for index, record in enumerate(manifest.get("shards", [])):
        if isinstance(record, str):
            record = {"shard_id": record, "path": record}
        shard_id = str(record.get("shard_id", record.get("id", f"shard-{index}")))
        shard_records.setdefault(shard_id, []).append(record)

    duplicate_ids = {
        shard_id for shard_id, records in shard_records.items() if len(records) > 1
    }
    all_shard_ids = list(shard_records)
    missing_ids: list[str] = []
    declared_paths = {
        shard_id: records[0].get("path") for shard_id, records in shard_records.items()
    }
    for shard_id, relative in declared_paths.items():
        if relative is None:
            missing_ids.append(shard_id)
            continue
        shard_path = Path(relative)
        if not shard_path.is_absolute():
            shard_path = base_dir / shard_path
        if not shard_path.exists():
            missing_ids.append(shard_id)

    raw_batches = manifest.get("component_batches", [])
    if isinstance(raw_batches, dict):
        batch_rows = []
        for key, value in raw_batches.items():
            if isinstance(value, dict):
                row = dict(value)
                row.setdefault("batch_id", key)
                batch_rows.append(row)
    elif isinstance(raw_batches, list):
        batch_rows = [dict(item) for item in raw_batches if isinstance(item, dict)]
    else:
        batch_rows = []

    groups_payload = manifest.get("groups", manifest.get("model_groups"))
    if not groups_payload:
        groups_payload = [
            {
                "group_id": str(manifest.get("group_id", "default")),
                "batch_ids": [row.get("batch_id", f"batch-{i}") for i, row in enumerate(batch_rows)],
                "shards": [str(item) for item in manifest.get("shard_ids", [])],
                "model": manifest.get("model", manifest.get("tensors", {})),
                "optimizer": manifest.get("optimizer", {}),
            }
        ]
    groups: list[ReconstructedGroup] = []
    for index, group in enumerate(groups_payload):
        groups.append(
            _load_group(
                manifest,
                group,
                index,
                base_dir,
                shard_records,
                duplicate_ids,
            )
        )

    top_issues: list[ShardIssue] = []
    for shard_id in sorted(duplicate_ids):
        top_issues.append(
            ShardIssue(
                "duplicate_shard_id",
                f"shard id {shard_id!r} occurs more than once",
                shard_id=shard_id,
            )
        )
    for shard_id in sorted(set(missing_ids)):
        top_issues.append(
            ShardIssue(
                "missing_shard_file",
                f"declared shard {shard_id!r} has no readable file",
                shard_id=shard_id,
            )
        )

    return ReconstructedArchive(
        manifest_path=manifest_path,
        groups=groups,
        component_batches=batch_rows,
        issues=top_issues,
        shard_ids=all_shard_ids,
        duplicate_shard_ids=sorted(duplicate_ids),
        missing_shard_ids=sorted(set(missing_ids)),
    )


def compare_checkpoint_views(
    reference: dict[str, Any],
    archive: ReconstructedArchive,
    *,
    tolerance: float = 1e-6,
) -> dict[str, Any]:
    reference_model = reference.get("model_state_dict", {})
    reference_optimizer = reference.get("optimizer_state_dict", {}).get("state", {})
    per_group: list[dict[str, Any]] = []
    overall_max = 0.0
    all_trusted = True
    for group in archive.groups:
        metrics: list[dict[str, Any]] = []
        group_max = 0.0
        missing: list[str] = []
        if not group.trusted or group.model_state is None:
            all_trusted = False
            per_group.append(
                {
                    "group_id": group.group_id,
                    "trusted": False,
                    "max_abs_difference": None,
                    "within_tolerance": False,
                    "issues": [issue.as_dict() for issue in group.issues],
                }
            )
            continue
        for name, expected in reference_model.items():
            actual = group.model_state.get(name)
            if actual is None:
                missing.append(name)
                continue
            expected_array = np.asarray(expected, dtype=np.float64)
            actual_array = np.asarray(actual, dtype=np.float64)
            if expected_array.shape != actual_array.shape:
                missing.append(f"{name}:shape")
                continue
            difference = float(np.max(np.abs(expected_array - actual_array))) if expected_array.size else 0.0
            group_max = max(group_max, difference)
            metrics.append(
                {
                    "metric": f"model.{name}",
                    "max_abs_difference": difference,
                }
            )
        optimizer_reference = reference_optimizer
        optimizer_actual = (
            group.optimizer_state.get("state", {}) if group.optimizer_state else {}
        )
        for param_name, expected_state in optimizer_reference.items():
            actual_state = optimizer_actual.get(param_name)
            if not isinstance(actual_state, dict):
                missing.append(f"optimizer.{param_name}")
                continue
            for field_name, expected in expected_state.items():
                actual = actual_state.get(field_name)
                if isinstance(expected, np.ndarray):
                    if not isinstance(actual, np.ndarray):
                        missing.append(f"optimizer.{param_name}.{field_name}")
                        continue
                    if expected.shape != actual.shape:
                        missing.append(f"optimizer.{param_name}.{field_name}:shape")
                        continue
                    difference = (
                        float(np.max(np.abs(expected - actual))) if expected.size else 0.0
                    )
                elif isinstance(expected, (int, float, bool)):
                    if actual is None or float(actual) != float(expected):
                        difference = float("inf")
                    else:
                        difference = 0.0
                else:
                    difference = 0.0 if actual == expected else float("inf")
                group_max = max(group_max, difference)
                metrics.append(
                    {
                        "metric": f"optimizer.{param_name}.{field_name}",
                        "max_abs_difference": difference,
                    }
                )
        overall_max = max(overall_max, group_max)
        per_group.append(
            {
                "group_id": group.group_id,
                "trusted": True,
                "max_abs_difference": group_max,
                "within_tolerance": group_max <= tolerance,
                "missing_metrics": missing,
                "metrics": metrics,
            }
        )
    return {
        "max_abs_difference": overall_max,
        "within_tolerance": all_trusted and overall_max <= tolerance,
        "groups": per_group,
    }


__all__ = [
    "ReconstructedArchive",
    "ReconstructedGroup",
    "ShardIssue",
    "compare_checkpoint_views",
    "load_archive",
]
