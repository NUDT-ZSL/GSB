"""确定性多站点样例日志生成器。

固定种子、固定场景和固定 JSON 序列化顺序，使重复生成逐字节一致。
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from .vectors import compare_vectors

DEFAULT_SEED = 20261203
SITE_A = "SITE_A"
SITE_B = "SITE_B"
SITE_C = "SITE_C"
SITES = (SITE_A, SITE_B, SITE_C)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLE_DIR = PROJECT_ROOT / "samples"


def vector(**counters: int) -> dict[str, int]:
    result = {site: 0 for site in SITES}
    for site, counter in counters.items():
        if site not in result:
            raise ValueError(f"未知站点: {site}")
        result[site] = int(counter)
    return {site: result[site] for site in SITES}


def make_entry(
    *,
    entry_id: str,
    site_id: str,
    plot_id: str,
    species_id: str,
    logical_time: int,
    version_vector: dict[str, int],
    changes: dict[str, Any],
) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "site_id": site_id,
        "plot_id": plot_id,
        "species_id": species_id,
        "logical_time": logical_time,
        "version_vector": version_vector,
        "changes": changes,
    }


def _baseline_records() -> list[dict[str, Any]]:
    zero = vector()
    return [
        {
            "plot_id": "P01",
            "species_id": "SP01",
            "snapshot_id": "BASE-2026Q4-P01-SP01",
            "version_vector": zero,
            "values": {"dbh_cm": 18.0, "crown_width_m": 4.0, "health_grade": "B"},
        },
        {
            "plot_id": "P02",
            "species_id": "SP02",
            "snapshot_id": "BASE-2026Q4-P02-SP02",
            "version_vector": vector(),
            "values": {"dbh_cm": 22.0, "crown_width_m": 5.2, "health_grade": "B"},
        },
        {
            "plot_id": "P03",
            "species_id": "SP03",
            "snapshot_id": "BASE-2026Q4-P03-SP03",
            "version_vector": vector(),
            "values": {"dbh_cm": 25.0, "crown_width_m": 6.0, "health_grade": "B"},
        },
        {
            "plot_id": "P04",
            "species_id": "SP04",
            "snapshot_id": "BASE-2026Q4-P04-SP04",
            "version_vector": vector(),
            "values": {"dbh_cm": 30.1, "crown_width_m": 7.4, "health_grade": "B"},
        },
        {
            "plot_id": "P05",
            "species_id": "SP05",
            "snapshot_id": "BASE-2026Q4-P05-SP05",
            "version_vector": vector(),
            "values": {"dbh_cm": 15.5, "crown_width_m": 3.6, "health_grade": "A"},
        },
    ]


def _scenario_entries() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    p01_a1 = make_entry(
        entry_id="TX-P01-SP01-A-001",
        site_id=SITE_A,
        plot_id="P01",
        species_id="SP01",
        logical_time=1,
        version_vector=vector(**{SITE_A: 1}),
        changes={"dbh_cm": 19.2},
    )
    p01_a2 = make_entry(
        entry_id="TX-P01-SP01-A-002",
        site_id=SITE_A,
        plot_id="P01",
        species_id="SP01",
        logical_time=2,
        version_vector=vector(**{SITE_A: 2}),
        changes={"dbh_cm": 20.5},
    )
    p01_b1 = make_entry(
        entry_id="TX-P01-SP01-B-001",
        site_id=SITE_B,
        plot_id="P01",
        species_id="SP01",
        logical_time=1,
        version_vector=vector(**{SITE_A: 2, SITE_B: 1}),
        changes={"health_grade": "A"},
    )

    p02_a1 = make_entry(
        entry_id="TX-P02-SP02-A-001",
        site_id=SITE_A,
        plot_id="P02",
        species_id="SP02",
        logical_time=1,
        version_vector=vector(**{SITE_A: 1}),
        changes={"dbh_cm": 23.8},
    )
    p02_b1 = make_entry(
        entry_id="TX-P02-SP02-B-001",
        site_id=SITE_B,
        plot_id="P02",
        species_id="SP02",
        logical_time=1,
        version_vector=vector(**{SITE_B: 1}),
        changes={"crown_width_m": 5.8},
    )

    p03_a1 = make_entry(
        entry_id="TX-P03-SP03-A-001",
        site_id=SITE_A,
        plot_id="P03",
        species_id="SP03",
        logical_time=1,
        version_vector=vector(**{SITE_A: 1}),
        changes={"dbh_cm": 26.4, "crown_width_m": 6.3},
    )
    p03_b1 = make_entry(
        entry_id="TX-P03-SP03-B-001",
        site_id=SITE_B,
        plot_id="P03",
        species_id="SP03",
        logical_time=1,
        version_vector=vector(**{SITE_B: 1}),
        changes={"dbh_cm": 27.1, "health_grade": "C"},
    )

    p04_a1 = make_entry(
        entry_id="TX-P04-SP04-A-001",
        site_id=SITE_A,
        plot_id="P04",
        species_id="SP04",
        logical_time=1,
        version_vector=vector(**{SITE_A: 1}),
        changes={"health_grade": "A", "crown_width_m": 7.8},
    )
    p04_b1 = make_entry(
        entry_id="TX-P04-SP04-B-001",
        site_id=SITE_B,
        plot_id="P04",
        species_id="SP04",
        logical_time=1,
        version_vector=vector(**{SITE_B: 1}),
        changes={"health_grade": "C", "dbh_cm": 30.6},
    )

    p05_a1 = make_entry(
        entry_id="TX-P05-SP05-A-001",
        site_id=SITE_A,
        plot_id="P05",
        species_id="SP05",
        logical_time=1,
        version_vector=vector(**{SITE_A: 1}),
        changes={"dbh_cm": 16.2},
    )
    p05_b1 = make_entry(
        entry_id="TX-P05-SP05-B-001",
        site_id=SITE_B,
        plot_id="P05",
        species_id="SP05",
        logical_time=1,
        version_vector=vector(**{SITE_B: 1}),
        changes={"crown_width_m": 3.9},
    )
    p05_c1 = make_entry(
        entry_id="TX-P05-SP05-C-001",
        site_id=SITE_C,
        plot_id="P05",
        species_id="SP05",
        logical_time=1,
        version_vector=vector(**{SITE_C: 1}),
        changes={"health_grade": "B"},
    )

    planned = [
        p01_a1,
        p01_a2,
        p01_b1,
        p02_a1,
        p02_b1,
        p03_a1,
        p03_b1,
        p04_a1,
        p04_b1,
        p05_a1,
        p05_b1,
        p05_c1,
    ]
    by_id = {entry["entry_id"]: entry for entry in planned}

    delivery_sequence = [
        p01_a1,
        p01_a2,
        copy.deepcopy(p01_a2),
        p01_b1,
        p02_a1,
        p02_b1,
        p03_a1,
        p03_b1,
        p04_a1,
        copy.deepcopy(p04_a1),
        p04_b1,
        p05_a1,
        p05_b1,
        p05_c1,
    ]
    return delivery_sequence, by_id


def _expected_merged_records() -> list[dict[str, Any]]:
    return [
        {
            "plot_id": "P01",
            "species_id": "SP01",
            "status": "auto_merged",
            "values": {"dbh_cm": 20.5, "crown_width_m": 4.0, "health_grade": "A"},
            "conflict_fields": [],
        },
        {
            "plot_id": "P02",
            "species_id": "SP02",
            "status": "auto_merged",
            "values": {"dbh_cm": 23.8, "crown_width_m": 5.8, "health_grade": "B"},
            "conflict_fields": [],
        },
        {
            "plot_id": "P03",
            "species_id": "SP03",
            "status": "requires_manual_confirmation",
            "values": {"dbh_cm": None, "crown_width_m": 6.3, "health_grade": "C"},
            "conflict_fields": ["dbh_cm"],
        },
        {
            "plot_id": "P04",
            "species_id": "SP04",
            "status": "requires_manual_confirmation",
            "values": {"dbh_cm": 30.6, "crown_width_m": 7.8, "health_grade": None},
            "conflict_fields": ["health_grade"],
        },
        {
            "plot_id": "P05",
            "species_id": "SP05",
            "status": "auto_merged",
            "values": {"dbh_cm": 16.2, "crown_width_m": 3.9, "health_grade": "B"},
            "conflict_fields": [],
        },
    ]


def _expected_conflicts() -> list[dict[str, Any]]:
    return [
        {
            "plot_id": "P03",
            "species_id": "SP03",
            "field_name": "dbh_cm",
            "conflict_relation": "concurrent",
            "candidates": [
                {
                    "value": 26.4,
                    "site_id": SITE_A,
                    "entry_id": "TX-P03-SP03-A-001",
                    "logical_time": 1,
                    "version_vector": vector(**{SITE_A: 1}),
                },
                {
                    "value": 27.1,
                    "site_id": SITE_B,
                    "entry_id": "TX-P03-SP03-B-001",
                    "logical_time": 1,
                    "version_vector": vector(**{SITE_B: 1}),
                },
            ],
        },
        {
            "plot_id": "P04",
            "species_id": "SP04",
            "field_name": "health_grade",
            "conflict_relation": "concurrent",
            "candidates": [
                {
                    "value": "A",
                    "site_id": SITE_A,
                    "entry_id": "TX-P04-SP04-A-001",
                    "logical_time": 1,
                    "version_vector": vector(**{SITE_A: 1}),
                    "delivery_count": 2,
                },
                {
                    "value": "C",
                    "site_id": SITE_B,
                    "entry_id": "TX-P04-SP04-B-001",
                    "logical_time": 1,
                    "version_vector": vector(**{SITE_B: 1}),
                },
            ],
        },
    ]


def _expected_sources() -> list[dict[str, Any]]:
    sources = [
        {"plot_id": "P01", "species_id": "SP01", "field_name": "dbh_cm", "adopted_value": 20.5, "source_kind": "log_entry", "site_id": SITE_A, "entry_id": "TX-P01-SP01-A-002", "logical_time": 2, "version_vector": vector(**{SITE_A: 2}), "version_vector_relation": "causal_successor"},
        {"plot_id": "P01", "species_id": "SP01", "field_name": "crown_width_m", "adopted_value": 4.0, "source_kind": "baseline_snapshot", "site_id": None, "entry_id": None, "logical_time": None, "version_vector": vector(), "version_vector_relation": "baseline_origin"},
        {"plot_id": "P01", "species_id": "SP01", "field_name": "health_grade", "adopted_value": "A", "source_kind": "log_entry", "site_id": SITE_B, "entry_id": "TX-P01-SP01-B-001", "logical_time": 1, "version_vector": vector(**{SITE_A: 2, SITE_B: 1}), "version_vector_relation": "causal_successor"},
        {"plot_id": "P02", "species_id": "SP02", "field_name": "dbh_cm", "adopted_value": 23.8, "source_kind": "log_entry", "site_id": SITE_A, "entry_id": "TX-P02-SP02-A-001", "logical_time": 1, "version_vector": vector(**{SITE_A: 1}), "version_vector_relation": "causal_successor"},
        {"plot_id": "P02", "species_id": "SP02", "field_name": "crown_width_m", "adopted_value": 5.8, "source_kind": "log_entry", "site_id": SITE_B, "entry_id": "TX-P02-SP02-B-001", "logical_time": 1, "version_vector": vector(**{SITE_B: 1}), "version_vector_relation": "concurrent"},
        {"plot_id": "P02", "species_id": "SP02", "field_name": "health_grade", "adopted_value": "B", "source_kind": "baseline_snapshot", "site_id": None, "entry_id": None, "logical_time": None, "version_vector": vector(), "version_vector_relation": "baseline_origin"},
        {"plot_id": "P03", "species_id": "SP03", "field_name": "crown_width_m", "adopted_value": 6.3, "source_kind": "log_entry", "site_id": SITE_A, "entry_id": "TX-P03-SP03-A-001", "logical_time": 1, "version_vector": vector(**{SITE_A: 1}), "version_vector_relation": "causal_successor"},
        {"plot_id": "P03", "species_id": "SP03", "field_name": "health_grade", "adopted_value": "C", "source_kind": "log_entry", "site_id": SITE_B, "entry_id": "TX-P03-SP03-B-001", "logical_time": 1, "version_vector": vector(**{SITE_B: 1}), "version_vector_relation": "concurrent"},
        {"plot_id": "P04", "species_id": "SP04", "field_name": "dbh_cm", "adopted_value": 30.6, "source_kind": "log_entry", "site_id": SITE_B, "entry_id": "TX-P04-SP04-B-001", "logical_time": 1, "version_vector": vector(**{SITE_B: 1}), "version_vector_relation": "concurrent"},
        {"plot_id": "P04", "species_id": "SP04", "field_name": "crown_width_m", "adopted_value": 7.8, "source_kind": "log_entry", "site_id": SITE_A, "entry_id": "TX-P04-SP04-A-001", "logical_time": 1, "version_vector": vector(**{SITE_A: 1}), "version_vector_relation": "causal_successor"},
        {"plot_id": "P05", "species_id": "SP05", "field_name": "dbh_cm", "adopted_value": 16.2, "source_kind": "log_entry", "site_id": SITE_A, "entry_id": "TX-P05-SP05-A-001", "logical_time": 1, "version_vector": vector(**{SITE_A: 1}), "version_vector_relation": "causal_successor"},
        {"plot_id": "P05", "species_id": "SP05", "field_name": "crown_width_m", "adopted_value": 3.9, "source_kind": "log_entry", "site_id": SITE_B, "entry_id": "TX-P05-SP05-B-001", "logical_time": 1, "version_vector": vector(**{SITE_B: 1}), "version_vector_relation": "concurrent"},
        {"plot_id": "P05", "species_id": "SP05", "field_name": "health_grade", "adopted_value": "B", "source_kind": "log_entry", "site_id": SITE_C, "entry_id": "TX-P05-SP05-C-001", "logical_time": 1, "version_vector": vector(**{SITE_C: 1}), "version_vector_relation": "concurrent"},
    ]
    return [{**source, "trace_status": "traced"} for source in sources]


def _partial_order(by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    edges = [
        ("P01::SP01", "TX-P01-SP01-A-001", "TX-P01-SP01-A-002", "causal_successor"),
        ("P01::SP01", "TX-P01-SP01-A-001", "TX-P01-SP01-B-001", "causal_successor"),
        ("P01::SP01", "TX-P01-SP01-A-002", "TX-P01-SP01-B-001", "causal_successor"),
        ("P02::SP02", "TX-P02-SP02-A-001", "TX-P02-SP02-B-001", "concurrent"),
        ("P03::SP03", "TX-P03-SP03-A-001", "TX-P03-SP03-B-001", "concurrent"),
        ("P04::SP04", "TX-P04-SP04-A-001", "TX-P04-SP04-B-001", "concurrent"),
        ("P05::SP05", "TX-P05-SP05-A-001", "TX-P05-SP05-B-001", "concurrent"),
        ("P05::SP05", "TX-P05-SP05-A-001", "TX-P05-SP05-C-001", "concurrent"),
        ("P05::SP05", "TX-P05-SP05-B-001", "TX-P05-SP05-C-001", "concurrent"),
    ]
    relations: list[dict[str, Any]] = []
    for object_key, left_id, right_id, expected in edges:
        left = by_id[left_id]
        right = by_id[right_id]
        if expected == "causal_successor":
            # 边的方向是“前驱 -> 后继”，因此以后继向量作为待判定更新。
            computed = compare_vectors(right["version_vector"], left["version_vector"])
        else:
            computed = compare_vectors(left["version_vector"], right["version_vector"])
        if computed != expected:
            raise RuntimeError(
                f"生成场景的内嵌偏序与向量运算不一致: {left_id} vs {right_id}, expected {expected}, got {computed}"
            )
        relations.append(
            {
                "object_key": object_key,
                "left_entry_id": left_id,
                "right_entry_id": right_id,
                "left_version_vector": left["version_vector"],
                "right_version_vector": right["version_vector"],
                "expected_relation": expected,
                "computed_relation": computed,
            }
        )
    return relations


def _expected_replay_relations() -> list[dict[str, str]]:
    return [
        {"entry_id": "TX-P01-SP01-A-001", "relation": "causal_successor"},
        {"entry_id": "TX-P01-SP01-A-002", "relation": "causal_successor"},
        {"entry_id": "TX-P01-SP01-B-001", "relation": "causal_successor"},
        {"entry_id": "TX-P02-SP02-A-001", "relation": "causal_successor"},
        {"entry_id": "TX-P02-SP02-B-001", "relation": "concurrent"},
        {"entry_id": "TX-P03-SP03-A-001", "relation": "causal_successor"},
        {"entry_id": "TX-P03-SP03-B-001", "relation": "concurrent"},
        {"entry_id": "TX-P04-SP04-A-001", "relation": "causal_successor"},
        {"entry_id": "TX-P04-SP04-B-001", "relation": "concurrent"},
        {"entry_id": "TX-P05-SP05-A-001", "relation": "causal_successor"},
        {"entry_id": "TX-P05-SP05-B-001", "relation": "concurrent"},
        {"entry_id": "TX-P05-SP05-C-001", "relation": "concurrent"},
    ]


def build_dataset(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    batch_id = f"CANOPY-{seed}-{rng.randrange(10_000, 100_000)}"
    entries, by_id = _scenario_entries()
    expected = {
        "schema_version": "1.0",
        "seed": seed,
        "batch_id": batch_id,
        "coverage": ["causal_chain", "different_field_concurrency", "same_field_conflict", "duplicate_delivery", "three_site_concurrency"],
        "version_vector_partial_order": _partial_order(by_id),
        "expected_replay_relations": _expected_replay_relations(),
        "expected_merged_records": _expected_merged_records(),
        "expected_field_conflicts": _expected_conflicts(),
        "expected_manual_confirmations": _expected_conflicts(),
        "expected_value_sources": _expected_sources(),
        "idempotency": {
            "duplicate_groups": 2,
            "raw_log_entries": len(entries),
            "unique_log_entries": len(by_id),
            "duplicate_entry_ids": [
                "TX-P01-SP01-A-002",
                "TX-P04-SP04-A-001",
            ],
        },
    }
    return {
        "schema_version": "1.0",
        "seed": seed,
        "batch_id": batch_id,
        "baseline": _baseline_records(),
        "entries": entries,
        "expected": expected,
    }


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_samples(
    output_dir: str | Path | None = None,
    *,
    seed: int = DEFAULT_SEED,
) -> dict[str, Path]:
    directory = Path(output_dir) if output_dir is not None else DEFAULT_SAMPLE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    dataset = build_dataset(seed)

    baseline_path = directory / "baseline_snapshot.json"
    log_path = directory / "transaction_log.json"
    expected_path = directory / "expected_reconciliation.json"
    manifest_path = directory / "sample_manifest.json"

    baseline_document = {
        "schema_version": dataset["schema_version"],
        "seed": dataset["seed"],
        "batch_id": dataset["batch_id"],
        "snapshot_id": "BASELINE-SNAPSHOT",
        "records": dataset["baseline"],
    }
    log_document = {
        "schema_version": dataset["schema_version"],
        "seed": dataset["seed"],
        "batch_id": dataset["batch_id"],
        "entries": dataset["entries"],
    }
    _write_json(baseline_path, baseline_document)
    _write_json(log_path, log_document)
    _write_json(expected_path, dataset["expected"])

    files = {
        "baseline_snapshot.json": {"sha256": _sha256_file(baseline_path), "bytes": baseline_path.stat().st_size},
        "transaction_log.json": {"sha256": _sha256_file(log_path), "bytes": log_path.stat().st_size},
        "expected_reconciliation.json": {"sha256": _sha256_file(expected_path), "bytes": expected_path.stat().st_size},
    }
    manifest = {
        "schema_version": "1.0",
        "generator": "canopy_kernel.generator",
        "seed": seed,
        "batch_id": dataset["batch_id"],
        "files": files,
    }
    _write_json(manifest_path, manifest)
    return {
        "baseline": baseline_path,
        "log": log_path,
        "expected": expected_path,
        "manifest": manifest_path,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="生成确定性森林冠层裁决样例 JSON")
    parser.add_argument("--output-dir", "-o", default=str(DEFAULT_SAMPLE_DIR), help="样例输出目录")
    parser.add_argument("--seed", "-s", type=int, default=DEFAULT_SEED, help="固定随机种子")
    args = parser.parse_args(argv)
    paths = generate_samples(args.output_dir, seed=args.seed)
    print(json.dumps({"ok": True, "seed": args.seed, "paths": {k: str(v) for k, v in paths.items()}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
