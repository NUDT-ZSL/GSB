"""Deterministic project configuration and claim-document sample generator."""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

from .config import read_json


GENERATOR_NAME = "deterministic_claim_sample/v1"


def default_config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "seed": 20261129,
        "partitioning": {
            "function": "record_key_mod",
            "partition_count": 8,
            "record_key_fields": ["case_no", "document_type"],
            "case_ranges": [
                {
                    "partition_id": "P00",
                    "start": "CASE-GROUP-0001",
                    "end": "CASE-GROUP-0001",
                },
                {
                    "partition_id": "P01",
                    "start": "CASE-GROUP-0002",
                    "end": "CASE-GROUP-0002",
                },
                {
                    "partition_id": "P02",
                    "start": "CASE-NORMAL-0001",
                    "end": "CASE-NORMAL-0007",
                },
                {
                    "partition_id": "P03",
                    "start": "CASE-NORMAL-0008",
                    "end": "CASE-NORMAL-0014",
                },
                {
                    "partition_id": "P04",
                    "start": "CASE-NORMAL-0015",
                    "end": "CASE-NORMAL-0021",
                },
                {
                    "partition_id": "P05",
                    "start": "CASE-NORMAL-0022",
                    "end": "CASE-NORMAL-0028",
                },
                {
                    "partition_id": "P06",
                    "start": "CASE-NORMAL-0029",
                    "end": "CASE-NORMAL-0035",
                },
                {
                    "partition_id": "P07",
                    "start": "CASE-NORMAL-0036",
                    "end": "CASE-NORMAL-9999",
                },
            ],
        },
        "thresholds": {
            "min_partition_records": 5,
            "hot_key_threshold": 12,
            "max_records_per_subpartition": 8,
        },
        "parallel_slots": 8,
        "parallel": {"per_record_ms": 2.0},
        "incremental": {
            "base_batch_id": "base-001",
            "append_batch_ids": ["append-001"],
            "routing_adjustment": {
                "function": "case_range",
                "partition_count": 8,
            },
        },
        "sample": {
            "normal_case_count": 40,
            "normal_base_records": 84,
            "append_normal_records": 22,
            "append_normal_case_no": "CASE-NORMAL-0011",
            "append_normal_document_type": "核赔单",
            "hot_case_specs": [
                {
                    "case_no": "CASE-GROUP-0001",
                    "document_type": "定损单",
                    "record_count": 34,
                    "amount_range_cents": [500000, 9000000],
                },
                {
                    "case_no": "CASE-GROUP-0002",
                    "document_type": "查勘单",
                    "record_count": 20,
                    "amount_range_cents": [300000, 7000000],
                },
            ],
            "append_hot_records": [
                {
                    "case_no": "CASE-GROUP-0001",
                    "document_type": "定损单",
                    "record_count": 6,
                    "amount_range_cents": [500000, 9000000],
                }
            ],
            "insurance_types": ["车险", "财产险", "责任险", "意健险"],
            "institutions": [
                "上海分公司",
                "北京分公司",
                "广东分公司",
                "江苏分公司",
                "浙江分公司",
                "四川分公司",
            ],
            "document_types": ["受理单", "查勘单", "定损单", "核赔单"],
        },
    }


def dump_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
    ) + "\n"


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_json(value), encoding="utf-8")


class _RecordFactory:
    def __init__(self, config: dict[str, Any]) -> None:
        self.sample = config["sample"]
        self.rng = random.Random(config["seed"])
        self.next_id = 1
        self.records: list[dict[str, Any]] = []

    def _next_record_id(self) -> str:
        record_id = f"DOC-{self.next_id:06d}"
        self.next_id += 1
        return record_id

    def add(
        self,
        *,
        batch_id: str,
        case_no: str,
        document_type: str,
        amount_range_cents: list[int],
    ) -> dict[str, Any]:
        insurance_types = self.sample["insurance_types"]
        institutions = self.sample["institutions"]
        low, high = amount_range_cents
        record = {
            "record_id": self._next_record_id(),
            "case_no": case_no,
            "document_type": document_type,
            "insurance_type": self.rng.choice(insurance_types),
            "institution": self.rng.choice(institutions),
            "loss_amount_cents": self.rng.randint(low, high),
            "batch_id": batch_id,
            "claim_stage": self.rng.choice(
                ["受理", "查勘", "定损", "核赔"]
            ),
        }
        self.records.append(record)
        return record

    def add_hot_group(
        self, batch_id: str, group: dict[str, Any]
    ) -> None:
        for _ in range(int(group["record_count"])):
            self.add(
                batch_id=batch_id,
                case_no=str(group["case_no"]),
                document_type=str(group["document_type"]),
                amount_range_cents=list(group["amount_range_cents"]),
            )

    def add_normal(self, batch_id: str, count: int) -> list[dict[str, Any]]:
        created: list[dict[str, Any]] = []
        case_count = int(self.sample["normal_case_count"])
        document_types = self.sample["document_types"]
        for _ in range(count):
            case_index = self.rng.randint(1, case_count)
            created.append(
                self.add(
                    batch_id=batch_id,
                    case_no=f"CASE-NORMAL-{case_index:04d}",
                    document_type=self.rng.choice(document_types),
                    amount_range_cents=[1000, 120000],
                )
            )
        return created


def generate_manifest(config: dict[str, Any]) -> dict[str, Any]:
    if "sample" not in config:
        raise ValueError("configuration must contain a 'sample' object")
    factory = _RecordFactory(config)
    base_batch = str(config.get("incremental", {}).get("base_batch_id", "base-001"))
    append_batch = str(
        config.get("incremental", {})
        .get("append_batch_ids", ["append-001"])[0]
    )

    for group in config["sample"]["hot_case_specs"]:
        factory.add_hot_group(base_batch, group)
    normal_base = factory.add_normal(
        base_batch, int(config["sample"]["normal_base_records"])
    )

    missing_target = normal_base[3]
    missing_target.pop("institution", None)
    negative_target = normal_base[17]
    negative_target["loss_amount_cents"] = -abs(
        int(negative_target["loss_amount_cents"])
    )
    duplicate_target = dict(normal_base[29])
    factory.records.append(duplicate_target)

    for group in config["sample"].get("append_hot_records", []):
        factory.add_hot_group(append_batch, group)
    append_case_no = str(
        config["sample"].get("append_normal_case_no", "CASE-NORMAL-0011")
    )
    append_document_type = str(
        config["sample"].get("append_normal_document_type", "核赔单")
    )
    for _ in range(int(config["sample"]["append_normal_records"])):
        factory.add(
            batch_id=append_batch,
            case_no=append_case_no,
            document_type=append_document_type,
            amount_range_cents=[1000, 120000],
        )

    append_missing = factory.add(
        batch_id=append_batch,
        case_no="CASE-NORMAL-0040",
        document_type="核赔单",
        amount_range_cents=[1000, 120000],
    )
    append_missing.pop("insurance_type", None)

    records = factory.records
    return {
        "schema_version": 1,
        "generator": GENERATOR_NAME,
        "generator_version": 1,
        "seed": int(config["seed"]),
        "batches": [
            {
                "batch_id": base_batch,
                "purpose": "initial-load",
                "record_count": sum(
                    1 for record in records if record["batch_id"] == base_batch
                ),
            },
            {
                "batch_id": append_batch,
                "purpose": "incremental-append",
                "record_count": sum(
                    1 for record in records if record["batch_id"] == append_batch
                ),
            },
        ],
        "boundary_record_contract": {
            "missing_required_field": "MISSING_REQUIRED_FIELD",
            "duplicate_record_key": "DUPLICATE_RECORD_KEY",
            "negative_loss_amount": "NEGATIVE_LOSS_AMOUNT",
            "all_records_retained": True,
        },
        "records": records,
    }


def generate_project(
    config_path: str | Path,
    manifest_path: str | Path,
    *,
    force_config: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    config_target = Path(config_path)
    if force_config or not config_target.exists():
        config = default_config()
        write_json(config_target, config)
    else:
        config = read_json(config_target)
    manifest = generate_manifest(config)
    write_json(manifest_path, manifest)
    return copy.deepcopy(config), manifest
