#!/usr/bin/env python3
"""Generate deterministic declarations and request traces for the demo."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def declarations() -> dict:
    return {
        "schema_version": 1,
        "device": {
            "name": "shared-nvme-array",
            "queue_depth": 10,
            "block_size_kb": 4,
            "service_iops": 2000,
            "service_bandwidth_mbps": 400,
            "priority_min": 0,
            "priority_max": 3,
        },
        "simulation": {
            "stats_window_ms": 1000,
            "overlimit_windows": 2,
            "recovery_windows": 2,
            "recovery_usage_ratio": 0.7,
            "starvation_threshold_ms": 20,
            "max_pending_requests": 80,
            "max_queue_wait_ms": 5000,
        },
        "tenants": [
            {
                "tenant_id": "dept-audit",
                "iops_limit": 20,
                "bandwidth_limit_mbps": 8,
                "weight": 4,
                "priority": 1,
                "burst_window_ms": 4000,
            },
            {
                "tenant_id": "dept-ops",
                "iops_limit": 8,
                "bandwidth_limit_mbps": 4,
                "weight": 1,
                "priority": 3,
                "burst_window_ms": 1000,
            },
            {
                "tenant_id": "dept-analytics",
                "iops_limit": 12,
                "bandwidth_limit_mbps": 6,
                "weight": 2,
                "priority": 2,
                "burst_window_ms": 1000,
            },
            {
                "tenant_id": "dept-small",
                "iops_limit": 5,
                "bandwidth_limit_mbps": 0.25,
                "weight": 1,
                "priority": 0,
                "burst_window_ms": 1000,
            },
        ],
    }


def requests() -> list[dict]:
    items: list[dict] = []

    for index in range(40):
        items.append(
            {
                "request_id": f"audit-{index:03d}",
                "tenant_id": "dept-audit",
                "arrival_ms": 0,
                "blocks": 8,
                "op": "read" if index % 2 == 0 else "write",
            }
        )
    for index in range(6):
        items.append(
            {
                "request_id": f"ops-{index:03d}",
                "tenant_id": "dept-ops",
                "arrival_ms": 0,
                "blocks": 2,
                "op": "read",
            }
        )
    for index in range(10):
        items.append(
            {
                "request_id": f"analytics-{index:03d}",
                "tenant_id": "dept-analytics",
                "arrival_ms": 0,
                "blocks": 4,
                "op": "write",
            }
        )

    for index in range(30):
        items.append(
            {
                "request_id": f"audit-{40 + index:03d}",
                "tenant_id": "dept-audit",
                "arrival_ms": 1000,
                "blocks": 8,
                "op": "read",
            }
        )

    for index in range(55):
        items.append(
            {
                "request_id": f"audit-{70 + index:03d}",
                "tenant_id": "dept-audit",
                "arrival_ms": 2100,
                "blocks": 4,
                "op": "write",
            }
        )

    for index in range(4):
        items.append(
            {
                "request_id": f"ops-{6 + index:03d}",
                "tenant_id": "dept-ops",
                "arrival_ms": 5200,
                "blocks": 2,
                "op": "read",
            }
        )
    for index in range(15):
        items.append(
            {
                "request_id": f"analytics-{10 + index:03d}",
                "tenant_id": "dept-analytics",
                "arrival_ms": 5200,
                "blocks": 4,
                "op": "read",
            }
        )

    items.append(
        {
            "request_id": "small-000",
            "tenant_id": "dept-small",
            "arrival_ms": 5600,
            "blocks": 16,
            "op": "read",
        }
    )
    return items


def config_changes() -> dict:
    return {
        "changes": [
            {
                "at_ms": 4000,
                "tenant_id": "dept-analytics",
                "field": "iops_limit",
                "value": 6,
            }
        ]
    }


def _write_json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="samples")
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    declaration_data = declarations()
    request_data = requests()
    base_data = [
        item for item in request_data if item["arrival_ms"] <= 2100
    ]
    append_data = [
        item for item in request_data if item["arrival_ms"] > 2100
    ]
    change_data = config_changes()

    files = {
        "declarations.json": declaration_data,
        "requests.json": request_data,
        "requests_base.json": base_data,
        "requests_append.json": append_data,
        "config_changes.json": change_data,
    }
    for name, value in files.items():
        _write_json(out_dir / name, value)

    manifest = {
        "generator": "scripts/generate_samples.py",
        "deterministic": True,
        "counts": {
            "tenants": len(declaration_data["tenants"]),
            "requests": len(request_data),
            "base_requests": len(base_data),
            "append_requests": len(append_data),
            "config_changes": len(change_data["changes"]),
        },
        "sha256": {
            name: _sha256(out_dir / name) for name in files
        },
    }
    _write_json(out_dir / "manifest.json", manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
