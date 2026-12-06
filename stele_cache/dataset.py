from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import normalize_config
from .errors import DatasetSchemaError, ShardReferenceError
from .io_utils import normalize_digest, read_json, read_jsonl, sha256_file


MANIFEST_FILE = "shard_manifest.json"
METADATA_FILE = "shard_metadata.json"
CONFIG_FILE = "cache_config.json"
REQUESTS_FILE = "requests.jsonl"
LINKS_FILE = "link_samples.jsonl"
TRUTH_FILE = "truth.json"


@dataclass
class Dataset:
    root: Path
    config: dict[str, Any]
    manifest: dict[str, Any]
    metadata: dict[str, Any]
    requests: list[dict[str, Any]]
    links: list[dict[str, Any]]
    truth: dict[str, Any] | None = None


def _records(payload: Any, label: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        for key in ("shards", "records", "items", "metadata"):
            value = payload.get(key)
            if isinstance(value, list):
                records = value
                break
        else:
            raise DatasetSchemaError(
                [{"code": "E_DATASET_SCHEMA", "file": label, "message": "Missing record list"}]
            )
    else:
        raise DatasetSchemaError(
            [{"code": "E_DATASET_SCHEMA", "file": label, "message": "Unsupported document"}]
        )
    result: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise DatasetSchemaError(
                [{"code": "E_DATASET_SCHEMA", "file": label, "index": index, "message": "Record must be object"}]
            )
        result.append(record)
    return result


def load_dataset(input_dir: str | Path) -> Dataset:
    root = Path(input_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Input dataset directory does not exist: {root}")
    raw_config = read_json(root / CONFIG_FILE)
    config = normalize_config(raw_config)
    manifest = read_json(root / MANIFEST_FILE)
    metadata = read_json(root / METADATA_FILE)
    requests = read_jsonl(root / REQUESTS_FILE)
    links = read_jsonl(root / LINKS_FILE)
    truth_path = root / TRUTH_FILE
    truth = read_json(truth_path) if truth_path.is_file() else None
    return Dataset(
        root=root,
        config=config,
        manifest=manifest,
        metadata=metadata,
        requests=requests,
        links=links,
        truth=truth,
    )


def manifest_shards(dataset: Dataset) -> list[dict[str, Any]]:
    return _records(dataset.manifest, MANIFEST_FILE)


def metadata_shards(dataset: Dataset) -> list[dict[str, Any]]:
    return _records(dataset.metadata, METADATA_FILE)


def validate_dataset(dataset: Dataset) -> dict[str, Any]:
    conflicts: list[dict[str, Any]] = []
    schema_errors: list[dict[str, Any]] = []

    manifest_records = manifest_shards(dataset)
    metadata_records = metadata_shards(dataset)
    manifest_by_id: dict[str, dict[str, Any]] = {}
    for index, shard in enumerate(manifest_records):
        shard_id = shard.get("shard_id")
        if shard_id is None:
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": MANIFEST_FILE, "index": index, "message": "Missing shard_id"}
            )
            continue
        shard_id = str(shard_id)
        if shard_id in manifest_by_id:
            conflicts.append(
                {
                    "code": "E_SHARD_REF",
                    "conflict_type": "duplicate_manifest_shard",
                    "shard_id": shard_id,
                    "file": MANIFEST_FILE,
                    "message": "Duplicate shard_id in manifest",
                }
            )
        manifest_by_id[shard_id] = shard
        if int(shard.get("length_bytes", -1)) <= 0:
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": MANIFEST_FILE, "shard_id": shard_id, "message": "Invalid length_bytes"}
            )

    metadata_by_id: dict[str, dict[str, Any]] = {}
    for index, meta in enumerate(metadata_records):
        shard_id = meta.get("shard_id")
        if shard_id is None:
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": METADATA_FILE, "index": index, "message": "Missing shard_id"}
            )
            continue
        shard_id = str(shard_id)
        if shard_id in metadata_by_id:
            conflicts.append(
                {
                    "code": "E_SHARD_REF",
                    "conflict_type": "duplicate_metadata_shard",
                    "shard_id": shard_id,
                    "file": METADATA_FILE,
                    "message": "Duplicate shard_id in metadata",
                }
            )
        metadata_by_id[shard_id] = meta

    seen_request_seqs: set[int] = set()
    previous_time: int | None = None
    for index, request in enumerate(dataset.requests):
        seq = request.get("seq", index)
        try:
            seq_int = int(seq)
        except (TypeError, ValueError):
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": REQUESTS_FILE, "index": index, "message": "Invalid seq"}
            )
            continue
        if seq_int in seen_request_seqs:
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": REQUESTS_FILE, "seq": seq_int, "message": "Duplicate request seq"}
            )
        seen_request_seqs.add(seq_int)
        try:
            request_time = int(request["logical_time_ms"])
        except (KeyError, TypeError, ValueError):
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": REQUESTS_FILE, "seq": seq_int, "message": "Invalid logical_time_ms"}
            )
            continue
        if request_time < 0:
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": REQUESTS_FILE, "seq": seq_int, "message": "Negative logical time"}
            )
        if previous_time is not None and request_time < previous_time:
            schema_errors.append(
                {
                    "code": "E_DATASET_SCHEMA",
                    "file": REQUESTS_FILE,
                    "seq": seq_int,
                    "message": "Request logical times must be non-decreasing in file order",
                }
            )
        previous_time = request_time

        shard_id = request.get("shard_id")
        if shard_id is None or str(shard_id) not in manifest_by_id:
            conflicts.append(
                {
                    "code": "E_SHARD_REF",
                    "conflict_type": "missing_shard_reference",
                    "seq": seq_int,
                    "logical_time_ms": request_time,
                    "shard_id": str(shard_id) if shard_id is not None else None,
                    "file": REQUESTS_FILE,
                    "message": "Request references a shard absent from the shard manifest",
                }
            )

    for shard_id, manifest_shard in manifest_by_id.items():
        meta = metadata_by_id.get(shard_id)
        if meta is None:
            conflicts.append(
                {
                    "code": "E_SHARD_REF",
                    "conflict_type": "missing_metadata",
                    "shard_id": shard_id,
                    "file": METADATA_FILE,
                    "message": "Manifest shard has no metadata record",
                }
            )
            continue
        for field in ("length_bytes", "digest"):
            manifest_value = manifest_shard.get(field)
            metadata_value = meta.get(field)
            if field == "digest":
                manifest_value = normalize_digest(manifest_value)
                metadata_value = normalize_digest(metadata_value)
            if manifest_value != metadata_value:
                conflicts.append(
                    {
                        "code": "E_SHARD_REF",
                        "conflict_type": f"metadata_{field}_mismatch",
                        "shard_id": shard_id,
                        "field": field,
                        "manifest_value": manifest_value,
                        "metadata_value": metadata_value,
                        "file": METADATA_FILE,
                        "message": f"{field} differs between manifest and metadata",
                    }
                )
        for field in ("stele_id", "category"):
            if field in manifest_shard and field in meta and manifest_shard[field] != meta[field]:
                conflicts.append(
                    {
                        "code": "E_SHARD_REF",
                        "conflict_type": f"metadata_{field}_mismatch",
                        "shard_id": shard_id,
                        "field": field,
                        "manifest_value": manifest_shard[field],
                        "metadata_value": meta[field],
                        "message": f"{field} differs between manifest and metadata",
                    }
                )

        payload_file = manifest_shard.get("payload_file")
        if payload_file:
            payload_path = dataset.root / str(payload_file)
            if not payload_path.is_file():
                conflicts.append(
                    {
                        "code": "E_SHARD_REF",
                        "conflict_type": "missing_payload",
                        "shard_id": shard_id,
                        "payload_file": payload_file,
                        "message": "Declared payload file does not exist",
                    }
                )
            else:
                actual_digest = sha256_file(payload_path)
                expected_digest = normalize_digest(manifest_shard.get("digest"))
                if expected_digest and actual_digest != expected_digest:
                    conflicts.append(
                        {
                            "code": "E_SHARD_REF",
                            "conflict_type": "payload_checksum_mismatch",
                            "shard_id": shard_id,
                            "payload_file": payload_file,
                            "expected_digest": expected_digest,
                            "actual_digest": actual_digest,
                            "message": "Payload SHA-256 does not match checksum summary",
                        }
                    )

    for shard_id in metadata_by_id:
        if shard_id not in manifest_by_id:
            conflicts.append(
                {
                    "code": "E_SHARD_REF",
                    "conflict_type": "orphan_metadata",
                    "shard_id": shard_id,
                    "file": METADATA_FILE,
                    "message": "Metadata shard is absent from manifest",
                }
            )

    link_times: list[int] = []
    for index, sample in enumerate(dataset.links):
        try:
            time_ms = int(sample["logical_time_ms"])
            bandwidth = float(sample["bandwidth_bps"])
            rtt = float(sample["rtt_ms"])
        except (KeyError, TypeError, ValueError) as exc:
            schema_errors.append(
                {"code": "E_DATASET_SCHEMA", "file": LINKS_FILE, "index": index, "message": str(exc)}
            )
            continue
        if bandwidth <= 0 or rtt < 0:
            schema_errors.append(
                {
                    "code": "E_DATASET_SCHEMA",
                    "file": LINKS_FILE,
                    "index": index,
                    "message": "Invalid bandwidth or RTT",
                }
            )
        link_times.append(time_ms)
    if link_times and link_times != sorted(link_times):
        schema_errors.append(
            {"code": "E_DATASET_SCHEMA", "file": LINKS_FILE, "message": "Link samples must be non-decreasing by logical time"}
        )
    if dataset.requests and dataset.links:
        first_link_time = min(link_times) if link_times else 0
        first_request_time = int(dataset.requests[0]["logical_time_ms"])
        if first_link_time > first_request_time:
            schema_errors.append(
                {
                    "code": "E_DATASET_SCHEMA",
                    "file": LINKS_FILE,
                    "message": "First link sample must be at or before first request",
                    "first_link_time_ms": first_link_time,
                    "first_request_time_ms": first_request_time,
                }
            )

    if schema_errors:
        raise DatasetSchemaError(schema_errors)
    if conflicts:
        raise ShardReferenceError(conflicts)

    return {
        "status": "ok",
        "business_code": None,
        "conflicts": [],
        "conflict_shard_ids": [],
        "manifest_shard_count": len(manifest_by_id),
        "metadata_shard_count": len(metadata_by_id),
        "request_count": len(dataset.requests),
        "link_sample_count": len(dataset.links),
        "payload_verified": bool(any(shard.get("payload_file") for shard in manifest_records)),
    }


def failure_report(error: ShardReferenceError) -> dict[str, Any]:
    return {
        "status": "failed",
        "business_code": error.business_code,
        "error_type": type(error).__name__,
        "message": str(error),
        "conflict_count": len(error.conflicts),
        "conflict_shard_ids": error.conflict_shard_ids(),
        "conflicts": error.conflicts,
    }
