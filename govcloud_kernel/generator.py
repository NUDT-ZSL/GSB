"""Deterministic synthetic government inference workload generator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .util import write_json

GENERATOR_VERSION = 1
MIB = 1024 * 1024
GIB = 1024 * MIB


def generated_project(seed: int = 20261129) -> dict[str, Any]:
    del seed  # The fixture is intentionally stable for every seed.
    return {
        "schema_version": "1.0",
        "project_id": "gov-inference-uid42a8691e",
        "metadata": {
            "generator": "govcloud_kernel.generator",
            "generator_version": GENERATOR_VERSION,
            "description": "Three government inference services with dependent model shards",
        },
        "requests": [
            {
                "request_id": "req-license-ocr-001",
                "service_ids": ["license-ocr"],
                "arrival_ms": 0.0,
                "deadline_ms": 12.0,
            },
            {
                "request_id": "req-material-classify-001",
                "service_ids": ["material-classify"],
                "arrival_ms": 5.0,
                "deadline_ms": 10.0,
            },
            {
                "request_id": "req-smart-review-001",
                "service_ids": ["smart-review"],
                "arrival_ms": 10.0,
                "deadline_ms": 15.0,
            },
        ],
        "services": [
            {
                "service_id": "license-ocr",
                "display_name": "证照识别",
                "request_id": "req-license-ocr-001",
                "rack_affinity": "rack-b",
            },
            {
                "service_id": "material-classify",
                "display_name": "材料分类",
                "request_id": "req-material-classify-001",
                "rack_affinity": "rack-c",
            },
            {
                "service_id": "smart-review",
                "display_name": "办件智能审核",
                "request_id": "req-smart-review-001",
                "rack_affinity": "rack-a",
            },
        ],
        "shards": [
            {
                "shard_id": "ocr-preprocess",
                "service_id": "license-ocr",
                "predecessors": [],
                "param_bytes": 384 * MIB,
                "compute": 18.0,
                "input_shape": [1, 3, 1024, 1024],
                "output_shape": [1, 3, 1024, 1024],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu", "gpu"],
            },
            {
                "shard_id": "ocr-detector",
                "service_id": "license-ocr",
                "predecessors": ["ocr-preprocess"],
                "param_bytes": 2 * GIB,
                "compute": 210.0,
                "input_shape": [1, 3, 1024, 1024],
                "output_shape": [1, 1024, 1024],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "npu"],
            },
            {
                "shard_id": "ocr-recognizer-a",
                "service_id": "license-ocr",
                "predecessors": ["ocr-detector"],
                "param_bytes": 2 * GIB + 512 * MIB,
                "compute": 280.0,
                "input_shape": [1, 1024, 1024],
                "output_shape": [1, 512, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "npu"],
            },
            {
                "shard_id": "ocr-recognizer-b",
                "service_id": "license-ocr",
                "predecessors": ["ocr-recognizer-a"],
                "param_bytes": 2 * GIB + 512 * MIB,
                "compute": 260.0,
                "input_shape": [1, 512, 768],
                "output_shape": [1, 512, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "npu"],
            },
            {
                "shard_id": "ocr-postprocess",
                "service_id": "license-ocr",
                "predecessors": ["ocr-recognizer-b"],
                "param_bytes": 256 * MIB,
                "compute": 25.0,
                "input_shape": [1, 512, 768],
                "output_shape": [1, 16],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu"],
            },
            {
                "shard_id": "material-normalize",
                "service_id": "material-classify",
                "predecessors": [],
                "param_bytes": 256 * MIB,
                "compute": 12.0,
                "input_shape": [1, 3, 768, 768],
                "output_shape": [1, 3, 768, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu", "gpu"],
            },
            {
                "shard_id": "material-embed",
                "service_id": "material-classify",
                "predecessors": ["material-normalize"],
                "param_bytes": 1536 * MIB,
                "compute": 90.0,
                "input_shape": [1, 3, 768, 768],
                "output_shape": [1, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "npu"],
            },
            {
                "shard_id": "material-classifier",
                "service_id": "material-classify",
                "predecessors": ["material-embed"],
                "param_bytes": 1024 * MIB,
                "compute": 46.0,
                "input_shape": [1, 768],
                "output_shape": [1, 24],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "cpu"],
            },
            {
                "shard_id": "material-audit",
                "service_id": "material-classify",
                "predecessors": ["material-classifier"],
                "param_bytes": 256 * MIB,
                "compute": 10.0,
                "input_shape": [1, 24],
                "output_shape": [1, 8],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu"],
            },
            {
                "shard_id": "review-preprocess",
                "service_id": "smart-review",
                "predecessors": [],
                "param_bytes": 256 * MIB,
                "compute": 20.0,
                "input_shape": [1, 128],
                "output_shape": [1, 128, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu", "gpu"],
            },
            {
                "shard_id": "review-encoder-a",
                "service_id": "smart-review",
                "predecessors": ["review-preprocess"],
                "param_bytes": 2 * GIB,
                "compute": 140.0,
                "input_shape": [1, 128, 768],
                "output_shape": [1, 128, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "npu"],
            },
            {
                "shard_id": "review-encoder-b",
                "service_id": "smart-review",
                "predecessors": ["review-encoder-a"],
                "param_bytes": 2 * GIB,
                "compute": 140.0,
                "input_shape": [1, 128, 768],
                "output_shape": [1, 128, 768],
                "dtype_bytes": 4,
                "compatible_device_types": ["gpu", "npu"],
            },
            {
                "shard_id": "review-rule-check",
                "service_id": "smart-review",
                "predecessors": ["review-encoder-b"],
                "param_bytes": 512 * MIB,
                "compute": 22.0,
                "input_shape": [1, 128, 768],
                "output_shape": [1, 64],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu"],
            },
            {
                "shard_id": "review-decision",
                "service_id": "smart-review",
                "predecessors": ["review-rule-check"],
                "param_bytes": 128 * MIB,
                "compute": 8.0,
                "input_shape": [1, 64],
                "output_shape": [1, 1],
                "dtype_bytes": 4,
                "compatible_device_types": ["cpu"],
            },
        ],
    }


def generated_devices() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "ledger_id": "gov-inference-mixed-ledger",
        "racks": [
            {
                "rack_id": "rack-a",
                "inter_rack_bandwidth_bytes_per_second": 2_000_000_000,
            },
            {
                "rack_id": "rack-b",
                "inter_rack_bandwidth_bytes_per_second": 1_800_000_000,
            },
            {
                "rack_id": "rack-c",
                "inter_rack_bandwidth_bytes_per_second": 2_200_000_000,
            },
        ],
        "devices": [
            {
                "device_id": "gpu-a1",
                "rack_id": "rack-a",
                "device_type": "gpu",
                "memory_bytes": 12 * GIB,
                "compute_weight": 4.0,
                "compute_capacity": 500.0,
                "bandwidth_bytes_per_second": 12_000_000_000,
                "active": True,
            },
            {
                "device_id": "cpu-a1",
                "rack_id": "rack-a",
                "device_type": "cpu",
                "memory_bytes": 8 * GIB,
                "compute_weight": 1.5,
                "compute_capacity": 500.0,
                "bandwidth_bytes_per_second": 10_000_000_000,
                "active": True,
            },
            {
                "device_id": "npu-a1",
                "rack_id": "rack-a",
                "device_type": "npu",
                "memory_bytes": 12 * GIB,
                "compute_weight": 5.0,
                "compute_capacity": 500.0,
                "bandwidth_bytes_per_second": 12_000_000_000,
                "active": True,
            },
            {
                "device_id": "cpu-b1",
                "rack_id": "rack-b",
                "device_type": "cpu",
                "memory_bytes": 6 * GIB,
                "compute_weight": 1.4,
                "compute_capacity": 400.0,
                "bandwidth_bytes_per_second": 10_000_000_000,
                "active": True,
            },
            {
                "device_id": "gpu-b1",
                "rack_id": "rack-b",
                "device_type": "gpu",
                "memory_bytes": 6 * GIB,
                "compute_weight": 4.2,
                "compute_capacity": 600.0,
                "bandwidth_bytes_per_second": 12_000_000_000,
                "active": True,
            },
            {
                "device_id": "npu-b1",
                "rack_id": "rack-b",
                "device_type": "npu",
                "memory_bytes": 8 * GIB,
                "compute_weight": 5.0,
                "compute_capacity": 650.0,
                "bandwidth_bytes_per_second": 12_000_000_000,
                "active": True,
            },
            {
                "device_id": "cpu-c1",
                "rack_id": "rack-c",
                "device_type": "cpu",
                "memory_bytes": 6 * GIB,
                "compute_weight": 1.5,
                "compute_capacity": 400.0,
                "bandwidth_bytes_per_second": 10_000_000_000,
                "active": True,
            },
            {
                "device_id": "gpu-c1",
                "rack_id": "rack-c",
                "device_type": "gpu",
                "memory_bytes": 8 * GIB,
                "compute_weight": 4.0,
                "compute_capacity": 500.0,
                "bandwidth_bytes_per_second": 12_000_000_000,
                "active": True,
            },
            {
                "device_id": "npu-c1",
                "rack_id": "rack-c",
                "device_type": "npu",
                "memory_bytes": 8 * GIB,
                "compute_weight": 4.5,
                "compute_capacity": 500.0,
                "bandwidth_bytes_per_second": 12_000_000_000,
                "active": True,
            },
        ],
    }


def generated_events() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "scenario_id": "ocr-gpu-failure-and-npu-expansion",
        "order_sensitive": True,
        "ordering_policy": {
            "primary": "at_ms ascending",
            "same_timestamp_priority": ["failure", "expansion"],
            "within_same_type": "input order, then event_id",
        },
        "events": [
            {
                "event_id": "evt-120-fail-gpu-b1",
                "at_ms": 120.0,
                "type": "failure",
                "device_id": "gpu-b1",
                "reason": "GPU node fault",
            },
            {
                "event_id": "evt-120-add-npu-b2",
                "at_ms": 120.0,
                "type": "expansion",
                "device": {
                    "device_id": "npu-b2",
                    "rack_id": "rack-b",
                    "device_type": "npu",
                    "memory_bytes": 8 * GIB,
                    "compute_weight": 5.5,
                    "compute_capacity": 650.0,
                    "bandwidth_bytes_per_second": 12_000_000_000,
                    "active": True,
                },
                "reason": "NPU expansion in OCR rack",
            },
        ],
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def write_inputs(out_dir: str | Path, seed: int = 20261129) -> dict[str, Any]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    files = {
        "project": generated_project(seed),
        "devices": generated_devices(),
        "events": generated_events(),
    }
    written: list[dict[str, Any]] = []
    for name, payload in files.items():
        path = target / f"{name}.json"
        write_json(path, payload)
        written.append(
            {
                "name": name,
                "path": str(path),
                "sha256": _sha256(path),
                "bytes": path.stat().st_size,
            }
        )
    return {
        "generator": "govcloud_kernel.generator",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "deterministic": True,
        "files": written,
        "order_sensitive_scenario": {
            "scenario_id": "ocr-gpu-failure-and-npu-expansion",
            "same_timestamp_events": [
                "evt-120-fail-gpu-b1",
                "evt-120-add-npu-b2",
            ],
            "required_order": [
                "evt-120-fail-gpu-b1",
                "evt-120-add-npu-b2",
            ],
        },
    }


def canonical_payload(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
