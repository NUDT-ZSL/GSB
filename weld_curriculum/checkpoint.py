from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .config import PipelineConfig
from .difficulty import BucketBoundaries
from .errors import BusinessError
from .model import SoftmaxClassifier
from .records import SampleRecord
from .storage import record_checkpoint_metadata


BUCKET_SNAPSHOT_VERSION = "bucket_snapshot_v1_truth_q40_q80_right_closed"


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def make_bucket_snapshot(
    boundaries: BucketBoundaries,
    samples: Sequence[SampleRecord],
) -> dict[str, Any]:
    sample_snapshot = [
        {
            "sample_id": sample.sample_id,
            "difficulty_score": sample.difficulty_score,
            "analytic_difficulty": sample.analytic_difficulty,
            "bucket": sample.bucket,
            "truth_bucket": sample.truth_bucket,
        }
        for sample in sorted(samples, key=lambda item: item.sample_id)
    ]
    payload = {
        "version": BUCKET_SNAPSHOT_VERSION,
        "boundaries": boundaries.to_dict(),
        "samples": sample_snapshot,
    }
    return {
        "version": BUCKET_SNAPSHOT_VERSION,
        "hash": _sha256_json(payload),
        "payload": payload,
    }


def config_hash(config: PipelineConfig) -> str:
    payload = {
        "rounds": config.rounds.to_dict(),
        "difficulty": {
            "loss_weight": config.difficulty.loss_weight,
            "confidence_weight": config.difficulty.confidence_weight,
            "bucket_ratios": list(config.difficulty.bucket_ratios),
            "tie_break": config.difficulty.tie_break,
            "interval_rule": config.difficulty.interval_rule,
        },
    }
    return _sha256_json(payload)


def model_hash(model: SoftmaxClassifier) -> str:
    payload = {
        "weight": model.weight.tolist(),
        "bias": model.bias.tolist(),
    }
    return _sha256_json(payload)


def save_checkpoint(
    path: Path,
    *,
    model: SoftmaxClassifier,
    round_no: int,
    strategy_name: str,
    strategy_id: str,
    config: PipelineConfig,
    bucket_snapshot: dict[str, Any],
    class_weights: dict[str, float],
    sampling_rng_state: dict[str, Any] | None = None,
    sampler_state: dict[str, Any] | None = None,
    cursors: dict[str, int] | None = None,
    sample_count: int | None = None,
    representative_sample_ids: dict[str, str] | None = None,
    connection: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    created_at = datetime.now(timezone.utc).isoformat()
    digest = model_hash(model)
    metadata = {
        "checkpoint_format_version": "weld_checkpoint_v1",
        "strategy_name": strategy_name,
        "strategy_id": strategy_id,
        "round_no": int(round_no),
        "config_hash": config_hash(config),
        "data_seed": config.rounds.seed,
        "sample_count": (
            config.rounds.sample_count if sample_count is None else int(sample_count)
        ),
        "bucket_snapshot_version": bucket_snapshot["version"],
        "bucket_snapshot_hash": bucket_snapshot["hash"],
        "bucket_snapshot": bucket_snapshot["payload"],
        "class_weights": class_weights,
        "sampling_rng_state": sampling_rng_state,
        "sampler_state": sampler_state,
        "cursors": cursors,
        "model_hash": digest,
        "created_at_utc": created_at,
        "representative_sample_ids": representative_sample_ids or {},
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as handle:
        np.savez_compressed(
            handle,
            weight=model.weight,
            bias=model.bias,
            metadata_json=np.asarray(_canonical_json(metadata)),
        )
    temporary.replace(path)
    sidecar = path.with_suffix(".json")
    sidecar.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if connection is not None:
        record_checkpoint_metadata(
            connection,
            strategy_name=strategy_name,
            strategy_id=strategy_id,
            round_no=round_no,
            checkpoint_path=str(path),
            bucket_snapshot_version=bucket_snapshot["version"],
            bucket_snapshot_hash=bucket_snapshot["hash"],
            config_hash=metadata["config_hash"],
            data_seed=metadata["data_seed"],
            sample_count=metadata["sample_count"],
            model_hash=digest,
            created_at_utc=created_at,
        )
    return metadata


@dataclass
class LoadedCheckpoint:
    path: Path
    round_no: int
    strategy_name: str
    strategy_id: str
    model: SoftmaxClassifier
    class_weights: dict[str, float]
    sampling_rng_state: dict[str, Any] | None
    sampler_state: dict[str, Any] | None
    cursors: dict[str, int] | None
    metadata: dict[str, Any]


def load_checkpoint(
    path: Path,
    *,
    expected_strategy_name: str | None = None,
    expected_strategy_id: str | None = None,
    expected_snapshot_version: str | None = None,
    expected_snapshot_hash: str | None = None,
    expected_data_seed: int | None = None,
    expected_sample_count: int | None = None,
) -> LoadedCheckpoint:
    if not path.exists():
        raise BusinessError(
            "E_CHECKPOINT_MISSING",
            "checkpoint_path",
            "checkpoint file does not exist",
            details={"path": str(path)},
        )
    try:
        with np.load(path, allow_pickle=False) as archive:
            weight = np.asarray(archive["weight"], dtype=np.float64)
            bias = np.asarray(archive["bias"], dtype=np.float64)
            metadata = json.loads(str(archive["metadata_json"].item()))
    except BusinessError:
        raise
    except Exception as exc:
        raise BusinessError(
            "E_CHECKPOINT_UNREADABLE",
            "checkpoint_path",
            "checkpoint could not be read",
            details={"path": str(path), "reason": str(exc)},
        ) from exc

    if expected_strategy_name is not None and metadata.get("strategy_name") != expected_strategy_name:
        raise BusinessError(
            "E_CHECKPOINT_STRATEGY_MISMATCH",
            "strategy_name",
            "checkpoint strategy name does not match the requested continuation",
            details={
                "expected": expected_strategy_name,
                "actual": metadata.get("strategy_name"),
            },
        )
    if expected_strategy_id is not None and metadata.get("strategy_id") != expected_strategy_id:
        raise BusinessError(
            "E_CHECKPOINT_STRATEGY_MISMATCH",
            "strategy_id",
            "checkpoint sampling strategy identifier does not match the requested continuation",
            details={
                "expected": expected_strategy_id,
                "actual": metadata.get("strategy_id"),
            },
        )
    if (
        expected_snapshot_version is not None
        and metadata.get("bucket_snapshot_version") != expected_snapshot_version
    ):
        raise BusinessError(
            "E_CHECKPOINT_BUCKET_SNAPSHOT_MISMATCH",
            "bucket_snapshot_version",
            "checkpoint bucket snapshot version is incompatible",
            details={
                "expected": expected_snapshot_version,
                "actual": metadata.get("bucket_snapshot_version"),
            },
        )
    if (
        expected_snapshot_hash is not None
        and metadata.get("bucket_snapshot_hash") != expected_snapshot_hash
    ):
        raise BusinessError(
            "E_CHECKPOINT_BUCKET_SNAPSHOT_MISMATCH",
            "bucket_snapshot_hash",
            "checkpoint bucket snapshot content hash does not match current difficulty buckets",
            details={
                "expected": expected_snapshot_hash,
                "actual": metadata.get("bucket_snapshot_hash"),
            },
        )
    if expected_data_seed is not None and metadata.get("data_seed") != expected_data_seed:
        raise BusinessError(
            "E_CHECKPOINT_DATA_MISMATCH",
            "data_seed",
            "checkpoint was produced from a different sample generator seed",
            details={
                "expected": expected_data_seed,
                "actual": metadata.get("data_seed"),
            },
        )
    if (
        expected_sample_count is not None
        and metadata.get("sample_count") != expected_sample_count
    ):
        raise BusinessError(
            "E_CHECKPOINT_DATA_MISMATCH",
            "sample_count",
            "checkpoint was produced from a different sample count",
            details={
                "expected": expected_sample_count,
                "actual": metadata.get("sample_count"),
            },
        )

    model = SoftmaxClassifier(weight.shape[0], weights=weight, bias=bias)
    if model_hash(model) != metadata.get("model_hash"):
        raise BusinessError(
            "E_CHECKPOINT_MODEL_HASH_MISMATCH",
            "model_hash",
            "checkpoint model tensors do not match their recorded digest",
            details={
                "expected": metadata.get("model_hash"),
                "actual": model_hash(model),
            },
        )
    round_no = metadata.get("round_no")
    if not isinstance(round_no, int) or round_no < 1:
        raise BusinessError(
            "E_CHECKPOINT_ROUND_INVALID",
            "round_no",
            "checkpoint round number is invalid",
            details={"value": round_no},
        )
    return LoadedCheckpoint(
        path=path,
        round_no=round_no,
        strategy_name=metadata["strategy_name"],
        strategy_id=metadata["strategy_id"],
        model=model,
        class_weights=dict(metadata["class_weights"]),
        sampling_rng_state=metadata.get("sampling_rng_state"),
        sampler_state=metadata.get("sampler_state"),
        cursors=metadata.get("cursors"),
        metadata=metadata,
    )
