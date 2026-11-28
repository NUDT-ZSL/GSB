from __future__ import annotations

import random
import shutil
from pathlib import Path
from typing import Any

from .errors import KernelError
from .model import SCHEMA, Catalog, write_catalog_tables
from .partitioning import DEFAULT_PARTITIONING, join_node
from .util import sha256_json, write_json


DEFAULT_SEED = 20261129
DEFAULT_NODES = 8
BASE_CASE_COUNT = 240
BASE_FILE_COUNT = 1200

FONDS = [
    ("F001", "市档案馆综合全宗", "综合管理", 1958, 34),
    ("F002", "市政府办公厅全宗", "政务文书", 1950, 23),
    ("F003", "市规划建设全宗", "基本建设", 1962, 16),
    ("F004", "市文教卫生全宗", "文教卫生", 1968, 11),
    ("F005", "市农业农村全宗", "农业农村", 1972, 9),
    ("F006", "市属企业改制全宗", "企业档案", 1985, 7),
]

YEARS = [2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025]
RETENTION = ["永久", "30年", "10年"]
BATCH_TIMES = [
    "2026-01-15T09:00:00Z",
    "2026-02-20T09:00:00Z",
    "2026-03-25T09:00:00Z",
]


def _fonds_row(
    fonds_no: str,
    fonds_name: str,
    category: str,
    established_year: int,
) -> dict[str, Any]:
    return {
        "fonds_no": fonds_no,
        "fonds_name": fonds_name,
        "category": category,
        "established_year": established_year,
    }


def _case_row(
    case_id: str,
    fonds_no: str,
    case_no: str,
    title: str,
    year: Any,
    retention_period: Any,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "fonds_no": fonds_no,
        "case_no": case_no,
        "title": title,
        "year": year,
        "retention_period": retention_period,
    }


def _file_row(
    file_id: str,
    case_id: str,
    file_no: str,
    pages: int,
    media_type: str,
) -> dict[str, Any]:
    return {
        "file_id": file_id,
        "case_id": case_id,
        "file_no": file_no,
        "pages": pages,
        "media_type": media_type,
    }


def _perturb_group_value(
    index: int,
    year: int,
    retention: str,
) -> tuple[Any, Any]:
    year_value: Any = year
    retention_value: Any = retention
    if index % 37 == 0:
        year_value = str(year)
    if index % 53 == 0:
        year_value = None
    if index % 41 == 0 and retention == "30年":
        retention_value = 30
    if index % 67 == 0:
        retention_value = None
    return year_value, retention_value


def _join_node(columns: list[str], values: list[Any], nodes: int) -> int:
    return join_node(columns, values, nodes)


def _file_target_weights(nodes: int) -> dict[int, int]:
    base = [8, 1, 2, 1, 1, 1, 1, 1]
    return {node: base[node % len(base)] for node in range(nodes)}


def generate_dataset(
    output_directory: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    nodes: int = DEFAULT_NODES,
    spec_path: str | Path | None = None,
) -> dict[str, Any]:
    if not isinstance(nodes, int) or isinstance(nodes, bool) or nodes <= 0:
        raise KernelError(
            "E_SPEC_PARTITION",
            f"nodes must be a positive integer, got {nodes!r}",
            field="nodes",
        )
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise KernelError(
            "E_SPEC_SEED",
            f"seed must be an integer, got {seed!r}",
            field="seed",
        )
    root = Path(output_directory)
    root.mkdir(parents=True, exist_ok=True)
    batches_dir = root / "batches"
    errors_dir = root / "errors"
    if batches_dir.exists():
        shutil.rmtree(batches_dir)
    if errors_dir.exists():
        shutil.rmtree(errors_dir)
    batches_dir.mkdir(parents=True, exist_ok=True)
    errors_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    fonds_rows = [
        _fonds_row(fonds_no, name, category, established_year)
        for fonds_no, name, category, established_year, _weight in FONDS
    ]
    fonds_weights = [weight for *_prefix, weight in FONDS]

    cases: list[dict[str, Any]] = []
    for index in range(BASE_CASE_COUNT):
        sequence = index + 1
        fonds_index = rng.choices(range(len(FONDS)), weights=fonds_weights, k=1)[0]
        fonds_no = FONDS[fonds_index][0]
        year = YEARS[rng.randrange(len(YEARS))]
        retention = RETENTION[rng.choices(range(len(RETENTION)), weights=[3, 4, 3], k=1)[0]]
        year_value, retention_value = _perturb_group_value(index, year, retention)
        case_id = f"C{sequence:06d}"
        cases.append(
            _case_row(
                case_id,
                fonds_no,
                f"{fonds_no}-{sequence:06d}",
                f"{fonds_no}第{sequence:06d}号案卷",
                year_value,
                retention_value,
            )
        )

    target_weights = _file_target_weights(nodes)
    case_weights: list[int] = []
    for index, case in enumerate(cases):
        target = _join_node(["case_id"], [case["case_id"]], nodes)
        hot = 5 if index % 17 == 0 else 1
        case_weights.append(target_weights[target] * hot)

    files: list[dict[str, Any]] = []
    for index in range(BASE_FILE_COUNT):
        sequence = index + 1
        case_index = rng.choices(range(len(cases)), weights=case_weights, k=1)[0]
        case = cases[case_index]
        pages = 1 + rng.randrange(80)
        media_type = ("扫描图像", "原生电子", "缩微胶片")[rng.randrange(3)]
        files.append(
            _file_row(
                f"D{sequence:07d}",
                case["case_id"],
                f"{case['case_no']}-{sequence:04d}",
                pages,
                media_type,
            )
        )

    base_catalog = Catalog({"fonds": fonds_rows, "cases": cases, "files": files})
    base_catalog.validate()

    batches: list[dict[str, Any]] = []
    next_case_sequence = BASE_CASE_COUNT + 1
    next_file_sequence = BASE_FILE_COUNT + 1
    existing_by_target: dict[int, list[dict[str, Any]]] = {
        node: [] for node in range(nodes)
    }
    for case in cases:
        target = _join_node(["case_id"], [case["case_id"]], nodes)
        existing_by_target[target].append(case)

    for batch_index, logical_time in enumerate(BATCH_TIMES, start=1):
        target_nodes = {batch_index % nodes, (batch_index + 1) % nodes}
        batch_case_count = 3 + (batch_index % 3)
        new_cases: list[dict[str, Any]] = []
        while len(new_cases) < batch_case_count:
            case_id = f"C{next_case_sequence:06d}"
            target = _join_node(["case_id"], [case_id], nodes)
            next_case_sequence += 1
            if target not in target_nodes:
                continue
            fonds_no = ("F001", "F004")[batch_index % 2]
            year = YEARS[(batch_index + len(new_cases)) % len(YEARS)]
            retention = RETENTION[(batch_index + len(new_cases)) % len(RETENTION)]
            year_value, retention_value = _perturb_group_value(
                BASE_CASE_COUNT + next_case_sequence + len(new_cases),
                year,
                retention,
            )
            new_cases.append(
                _case_row(
                    case_id,
                    fonds_no,
                    f"{fonds_no}-{case_id[1:]}",
                    f"{fonds_no}增量第{case_id[1:]}号案卷",
                    year_value,
                    retention_value,
                )
            )
            existing_by_target[target].append(new_cases[-1])

        candidate_cases = [
            case
            for node in sorted(target_nodes)
            for case in existing_by_target[node]
        ]
        if not candidate_cases:
            candidate_cases = list(cases) + [
                case for batch in batches for case in batch["cases"]
            ]
        new_files: list[dict[str, Any]] = []
        file_count = 16 + batch_index * 3
        for offset in range(file_count):
            case = candidate_cases[(offset * 7 + batch_index * 3) % len(candidate_cases)]
            file_id = f"D{next_file_sequence:07d}"
            next_file_sequence += 1
            new_files.append(
                _file_row(
                    file_id,
                    case["case_id"],
                    f"{case['case_no']}-{file_id[1:]}",
                    1 + ((offset * 11 + batch_index * 5) % 60),
                    ("扫描图像", "原生电子")[(offset + batch_index) % 2],
                )
            )

        batches.append(
            {
                "batch_id": f"batch-{batch_index:03d}",
                "logical_time": logical_time,
                "sequence": batch_index,
                "cases": new_cases,
                "files": new_files,
            }
        )

    write_catalog_tables(root, base_catalog)
    batch_entries: list[dict[str, Any]] = []
    for batch in batches:
        relative = f"batches/{batch['batch_id']}.json"
        write_json(root / relative, batch)
        batch_entries.append(
            {
                "batch_id": batch["batch_id"],
                "file": relative,
                "logical_time": batch["logical_time"],
                "sequence": batch["sequence"],
                "sha256": sha256_json(batch),
                "case_rows": len(batch["cases"]),
                "file_rows": len(batch["files"]),
            }
        )

    invalid_batch = {
        "batch_id": "invalid-fonds-batch",
        "logical_time": "2026-04-01T09:00:00Z",
        "cases": [
            _case_row(
                "C_INVALID_FONDS",
                "F999",
                "F999-INVALID",
                "非法全宗号示例",
                2026,
                "永久",
            )
        ],
        "files": [],
    }
    write_json(errors_dir / "invalid_fonds_batch.json", invalid_batch)

    spec = build_default_spec(seed=seed, nodes=nodes)
    if spec_path is None:
        spec_path = root / "query_spec.json"
    write_json(spec_path, spec)

    manifest = {
        "format_version": 1,
        "seed": seed,
        "nodes": nodes,
        "generated_by": "archive_kernel.generator.v1",
        "tables": {
            table_name: {
                "rows": len(base_catalog.tables[table_name]),
                "sha256": base_catalog.table_digest(table_name),
            }
            for table_name in SCHEMA
        },
        "batches": batch_entries,
        "batch_order": [entry["batch_id"] for entry in batch_entries],
        "spec": str(Path(spec_path)),
        "invalid_batch_fixture": str(errors_dir / "invalid_fonds_batch.json"),
    }
    manifest["dataset_sha256"] = sha256_json(
        {
            "tables": {
                table_name: entry["sha256"]
                for table_name, entry in manifest["tables"].items()
            },
            "batches": [entry["sha256"] for entry in batch_entries],
        }
    )
    write_json(root / "manifest.json", manifest)
    return manifest


def build_default_spec(*, seed: int = DEFAULT_SEED, nodes: int = DEFAULT_NODES) -> dict[str, Any]:
    partitioning = {
        table: dict(config) for table, config in DEFAULT_PARTITIONING.items()
    }
    return {
        "spec_version": 1,
        "name": "public_catalog_analysis",
        "seed": seed,
        "nodes": nodes,
        "partitioning": partitioning,
        "queries": [
            {
                "id": "q_case_count_by_fonds",
                "description": "按全宗统计案卷数量",
                "from": {"table": "fonds", "alias": "f"},
                "joins": [
                    {
                        "id": "j_fonds_cases",
                        "type": "inner",
                        "table": "cases",
                        "alias": "c",
                        "on": [{"left": "f.fonds_no", "right": "c.fonds_no"}],
                    }
                ],
                "group_by": [
                    {"expr": "f.fonds_no", "as": "fonds_no"},
                    {"expr": "f.fonds_name", "as": "fonds_name"},
                ],
                "aggregates": [
                    {"function": "count", "expr": "*", "as": "case_count"}
                ],
                "order_by": ["fonds_no"],
            },
            {
                "id": "q_file_pages_by_year_retention",
                "description": "按年度与保管期限汇总文件页数",
                "from": {"table": "cases", "alias": "c"},
                "joins": [
                    {
                        "id": "j_cases_files",
                        "type": "inner",
                        "table": "files",
                        "alias": "d",
                        "on": [{"left": "c.case_id", "right": "d.case_id"}],
                    }
                ],
                "group_by": [
                    {
                        "expr": "c.year",
                        "as": "year",
                        "normalize": "year",
                    },
                    {
                        "expr": "c.retention_period",
                        "as": "retention_period",
                        "normalize": "retention",
                    },
                ],
                "aggregates": [
                    {"function": "sum", "expr": "d.pages", "as": "file_pages"},
                    {"function": "count", "expr": "*", "as": "file_count"},
                ],
                "order_by": ["year", "retention_period"],
            },
        ],
        "normalization_rules": {
            name: rule for name, rule in (
                ("year", (
                    "null/blank -> UNKNOWN_YEAR; integer or integer-like string -> "
                    "canonical decimal without leading zeros; other values -> INVALID_YEAR"
                )),
                ("retention", (
                    "null/blank -> UNKNOWN_RETENTION; 30 and '30' and '30年' -> '30年'; "
                    "'永久' is preserved; other values -> 'OTHER:<trimmed text>'"
                )),
            )
        },
    }
