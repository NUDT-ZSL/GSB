"""确定性水表读数与多条件查询样本生成器。

固定整数种子 + 规模参数 -> 逐行相同的读数记录与查询组合。
住户编码与抄表批次通过预设偏斜强度 skew 关联：每户有一个确定性“亲和批次”，
每行以概率 skew 落在该户亲和批次，否则在全部批次上均匀抽取。

运行入口：
    python -m waterstat.cli generate [--seed 20261202] [--n-rows 21600] ...
或：
    python run_pipeline.py generate
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import (
    COLUMN_BATCH,
    COLUMN_HOUSEHOLD,
    COLUMN_INSPECTION,
    COLUMN_METER,
    COLUMN_READING,
    GenConfig,
    READING_COLUMNS,
)
from .predicate import (
    predicate_combo_string,
    partition_id_for_batch,
    row_matches,
)
from .snapshot import atomic_write_json

GENERATOR_VERSION = "waterstat-generator-1.0"


@dataclass
class Household:
    code: str
    index: int
    meters: list[str]
    affinity_batch: int


@dataclass
class GeneratedDataset:
    config: GenConfig
    households: list[Household]
    records: list[dict[str, Any]]
    queries: list[dict[str, Any]]
    readings_sha256: str = ""


def household_code(index0: int) -> str:
    return f"H{index0 + 1:06d}"


def meter_code(household_index0: int, meter_seq0: int) -> str:
    return f"M{household_index0 + 1:06d}-{meter_seq0 + 1}"


def _inspection_choice(rng: random.Random, cfg: GenConfig) -> str:
    return rng.choices(
        list(cfg.inspection_values), weights=list(cfg.inspection_weights), k=1
    )[0]


def generate_households(rng: random.Random, cfg: GenConfig) -> list[Household]:
    """先生成住户维度：表计数量、表计编号与亲和批次（决定 H×B 关联强度）。"""
    households: list[Household] = []
    for h_idx in range(cfg.n_households):
        meter_count = 1 + (1 if rng.random() < 0.35 else 0)
        meters = [meter_code(h_idx, m) for m in range(meter_count)]
        affinity = rng.randint(1, cfg.n_batches)
        households.append(
            Household(
                code=household_code(h_idx),
                index=h_idx,
                meters=meters,
                affinity_batch=affinity,
            )
        )
    return households


def generate_records(
    rng: random.Random, cfg: GenConfig, households: list[Household]
) -> list[dict[str, Any]]:
    """按固定顺序逐行生成五列读数表记录。"""
    records: list[dict[str, Any]] = []
    for _ in range(cfg.n_rows):
        hh = households[rng.randrange(cfg.n_households)]
        if rng.random() < cfg.skew:
            batch_no = hh.affinity_batch
        else:
            batch_no = rng.randint(1, cfg.n_batches)
        meter_id = rng.choice(hh.meters)
        # 读数：住户基线（弱差异）+ 月度趋势 + 高斯噪声 + 少量异常尖峰
        baseline = 150.0 + (hh.index % 12) * 3.0
        trend = 2.0 * batch_no
        noise = rng.gauss(0.0, 9.0)
        spike = rng.uniform(20.0, 60.0) if rng.random() < 0.02 else 0.0
        reading = round(max(1.0, baseline + trend + noise + spike), 2)
        inspection = _inspection_choice(rng, cfg)
        records.append(
            {
                COLUMN_HOUSEHOLD: hh.code,
                COLUMN_METER: meter_id,
                COLUMN_BATCH: batch_no,
                COLUMN_READING: reading,
                COLUMN_INSPECTION: inspection,
            }
        )
    return records


def _embedded_truth(
    records: list[dict[str, Any]], predicates: list[dict], year: int
) -> tuple[int, list[str], int]:
    """生成器内嵌真实行数/真实分区集合/H+B 对数（与主扫描口径一致）。"""
    true_rows = 0
    hb_rows = 0
    partitions: set[str] = set()
    hb_preds = [p for p in predicates if p["column"] != COLUMN_INSPECTION]
    for record in records:
        if row_matches(record, predicates):
            true_rows += 1
            partitions.add(partition_id_for_batch(record[COLUMN_BATCH], year))
        if row_matches(record, hb_preds):
            hb_rows += 1
    return true_rows, sorted(partitions), hb_rows


def build_queries(
    cfg: GenConfig, households: list[Household], records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """构造多条件查询组合。

    采用确定性分层轮转，保证覆盖：
    - full_range: 住户等值 + 全年批次范围 + 各类检定结果
    - edge_cut:  跨粗桶边界的两月范围且包含该户亲和批次（v1 粗桶插值失真）
    - affinity_window: 亲和批次附近三个月窗口
    - tail_window: 远离亲和批次的月份窗口（联合低频单元/近似合并回退）
    - inspection_broad: 宽批次范围 + FAIL/PENDING 等值
    """
    qrng = random.Random(cfg.seed ^ 0x5EED_2024)
    by_affinity: dict[int, list[Household]] = {}
    for hh in households:
        by_affinity.setdefault(hh.affinity_batch, []).append(hh)

    strata_cycle = [
        "full_range",
        "edge_cut",
        "affinity_window",
        "tail_window",
        "inspection_broad",
        "random_mix",
    ]
    stratum_seen: dict[str, int] = {name: 0 for name in strata_cycle}
    queries: list[dict[str, Any]] = []

    for i in range(cfg.n_queries):
        stratum = strata_cycle[i % len(strata_cycle)]
        k = stratum_seen[stratum]
        stratum_seen[stratum] += 1

        if stratum == "full_range":
            # 全年批次范围：H×B 联合统计在 v1/v2 都应为精确（整桶覆盖）
            hh = households[(i * 53 + 17) % cfg.n_households]
            lo, hi = 1, cfg.n_batches
            insp = ["PASS", "PASS", "FAIL", "PENDING"][k % 4]
        elif stratum == "edge_cut":
            # 亲和月份恰为 v1 粗桶（3 个月/桶）的末月 3/6/9/12；
            # 单月范围只占粗桶跨度的 1/3，线性插值必然大幅失真，v2 月桶精确恢复
            target_affinity = (3, 6, 9, 12)[k % 4]
            candidates = by_affinity.get(target_affinity, households)
            hh = candidates[k % len(candidates)]
            lo = hi = target_affinity
            insp = "PASS"
        elif stratum == "affinity_window":
            # 亲和批次附近三个月窗口：部分对齐粗桶、部分切边，形成自然误差梯度
            hh = households[(i * 97 + 5) % cfg.n_households]
            a = hh.affinity_batch
            lo = max(1, a - 1)
            hi = min(cfg.n_batches, a + 1)
            insp = "PASS"
        elif stratum == "tail_window":
            # 远离亲和批次的单月：联合低频单元，可能落入预算合并近似桶而触发回退
            hh = households[(i * 31 + 23) % cfg.n_households]
            a = hh.affinity_batch
            offset = 4 + (k % 5)
            target = ((a - 1 + offset) % cfg.n_batches) + 1
            lo = hi = target
            insp = "PASS"
        elif stratum == "inspection_broad":
            # 包含亲和月的六个月宽窗口 + 罕见检定结果等值：切片行数充足，
            # 用于检验第三谓词单列频度组合下的端到端偏差
            hh = households[(i * 71 + 41) % cfg.n_households]
            a = hh.affinity_batch
            lo = max(1, a - 3)
            hi = min(cfg.n_batches, a + 2)
            insp = ["FAIL", "PASS", "PENDING", "FAIL"][k % 4]
        else:  # random_mix
            hh = households[qrng.randrange(cfg.n_households)]
            width = qrng.randint(1, 6)
            lo = qrng.randint(1, cfg.n_batches - width)
            hi = min(cfg.n_batches, lo + width)
            insp = "PASS"

        predicates = [
            {"column": COLUMN_HOUSEHOLD, "op": "eq", "value": hh.code},
            {"column": COLUMN_BATCH, "op": "between", "lo": int(lo), "hi": int(hi)},
            {"column": COLUMN_INSPECTION, "op": "eq", "value": insp},
        ]
        true_rows, true_partitions, hb_rows = _embedded_truth(
            records, predicates, cfg.year
        )
        queries.append(
            {
                "query_id": f"Q{i + 1:03d}",
                "stratum": stratum,
                "description": f"{stratum} 组合：{predicate_combo_string(predicates)}",
                "predicates": predicates,
                "predicate_combo": predicate_combo_string(predicates),
                "household_code": hh.code,
                "affinity_batch": hh.affinity_batch,
                "embedded_true_rows": true_rows,
                "embedded_true_partitions": true_partitions,
                "embedded_hb_rows": hb_rows,
            }
        )
    return queries


def canonical_records_hash(records: list[dict[str, Any]]) -> str:
    """对逐行记录做规范序列化哈希，供确定性校验。"""
    lines = []
    for record in records:
        lines.append(
            "|".join(
                str(record[column]) for column in READING_COLUMNS
            )
        )
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return digest


def generate_dataset(cfg: GenConfig) -> GeneratedDataset:
    """生成完整数据集（不写盘）。"""
    rng = random.Random(cfg.seed)
    households = generate_households(rng, cfg)
    records = generate_records(rng, cfg, households)
    queries = build_queries(cfg, households, records)
    return GeneratedDataset(
        config=cfg,
        households=households,
        records=records,
        queries=queries,
        readings_sha256=canonical_records_hash(records),
    )


def write_database(dataset: GeneratedDataset, db_path: str | Path) -> None:
    """整体重建 SQLite 数据库（先删旧文件再建表写入），保证可重复。"""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                household_code TEXT NOT NULL,
                meter_id TEXT NOT NULL,
                batch_no INTEGER NOT NULL,
                reading REAL NOT NULL,
                inspection_result TEXT NOT NULL
            );
            CREATE INDEX idx_readings_household ON readings(household_code);
            CREATE INDEX idx_readings_meter ON readings(meter_id);
            CREATE INDEX idx_readings_batch ON readings(batch_no);
            CREATE INDEX idx_readings_inspection ON readings(inspection_result);
            CREATE INDEX idx_readings_hb ON readings(household_code, batch_no);

            CREATE TABLE household_dim (
                household_code TEXT PRIMARY KEY,
                meter_count INTEGER NOT NULL,
                affinity_batch INTEGER NOT NULL
            );

            CREATE TABLE partition_registry (
                partition_id TEXT PRIMARY KEY,
                batch_no INTEGER NOT NULL UNIQUE,
                month_label TEXT NOT NULL,
                row_count INTEGER NOT NULL
            );

            CREATE TABLE query_specs (
                query_id TEXT PRIMARY KEY,
                stratum TEXT NOT NULL,
                predicates_json TEXT NOT NULL,
                predicate_combo TEXT NOT NULL,
                embedded_true_rows INTEGER NOT NULL,
                embedded_true_partitions_json TEXT NOT NULL,
                embedded_hb_rows INTEGER NOT NULL
            );

            CREATE TABLE generation_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            """
            INSERT INTO readings
                (household_code, meter_id, batch_no, reading, inspection_result)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                tuple(record[column] for column in READING_COLUMNS)
                for record in dataset.records
            ],
        )
        conn.executemany(
            "INSERT INTO household_dim VALUES (?, ?, ?)",
            [
                (hh.code, len(hh.meters), hh.affinity_batch)
                for hh in dataset.households
            ],
        )

        batch_counts: dict[int, int] = {}
        for record in dataset.records:
            batch = record[COLUMN_BATCH]
            batch_counts[batch] = batch_counts.get(batch, 0) + 1
        conn.executemany(
            "INSERT INTO partition_registry VALUES (?, ?, ?, ?)",
            [
                (
                    partition_id_for_batch(batch, dataset.config.year),
                    batch,
                    f"{dataset.config.year}-{batch:02d}",
                    batch_counts[batch],
                )
                for batch in sorted(batch_counts)
            ],
        )
        conn.executemany(
            """
            INSERT INTO query_specs
                (query_id, stratum, predicates_json, predicate_combo,
                 embedded_true_rows, embedded_true_partitions_json, embedded_hb_rows)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    q["query_id"],
                    q["stratum"],
                    json.dumps(q["predicates"], ensure_ascii=False, sort_keys=True),
                    q["predicate_combo"],
                    q["embedded_true_rows"],
                    json.dumps(q["embedded_true_partitions"], ensure_ascii=False),
                    q["embedded_hb_rows"],
                )
                for q in dataset.queries
            ],
        )
        meta = {
            "generator_version": GENERATOR_VERSION,
            "seed": str(dataset.config.seed),
            "n_households": str(dataset.config.n_households),
            "n_batches": str(dataset.config.n_batches),
            "n_rows": str(dataset.config.n_rows),
            "skew": str(dataset.config.skew),
            "n_queries": str(dataset.config.n_queries),
            "year": str(dataset.config.year),
            "readings_sha256": dataset.readings_sha256,
        }
        conn.executemany(
            "INSERT INTO generation_meta VALUES (?, ?)", list(meta.items())
        )
        conn.commit()
    finally:
        conn.close()


def write_query_manifest(dataset: GeneratedDataset, output_dir: str | Path) -> Path:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    queries_path = output_dir / "queries.json"
    atomic_write_json(queries_path, dataset.queries)
    manifest = {
        "generator_version": GENERATOR_VERSION,
        "config": dataset.config.to_dict(),
        "readings_sha256": dataset.readings_sha256,
        "household_count": len(dataset.households),
        "meter_count": sum(len(hh.meters) for hh in dataset.households),
        "record_count": len(dataset.records),
        "query_count": len(dataset.queries),
    }
    atomic_write_json(output_dir / "generation_manifest.json", manifest)
    return queries_path


def run_generate(
    cfg: GenConfig, root: str | Path
) -> GeneratedDataset:
    """生成器入口：生成数据、写 SQLite 与查询清单，返回数据集。"""
    root = Path(root)
    dataset = generate_dataset(cfg)
    write_database(dataset, root / "data" / "water_meters.db")
    write_query_manifest(dataset, root / "output")
    return dataset


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="确定性水表读数样本生成器")
    parser.add_argument("--seed", type=int, default=GenConfig.seed)
    parser.add_argument("--n-households", type=int, default=GenConfig.n_households)
    parser.add_argument("--n-batches", type=int, default=GenConfig.n_batches)
    parser.add_argument("--n-rows", type=int, default=GenConfig.n_rows)
    parser.add_argument("--skew", type=float, default=GenConfig.skew)
    parser.add_argument("--n-queries", type=int, default=GenConfig.n_queries)
    parser.add_argument("--year", type=int, default=GenConfig.year)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parent.parent
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = GenConfig(
        seed=args.seed,
        n_households=args.n_households,
        n_batches=args.n_batches,
        n_rows=args.n_rows,
        skew=args.skew,
        n_queries=args.n_queries,
        year=args.year,
    )
    dataset = run_generate(cfg, args.root)
    print(
        f"[generate] seed={cfg.seed} rows={len(dataset.records)} "
        f"households={len(dataset.households)} queries={len(dataset.queries)} "
        f"sha256={dataset.readings_sha256[:16]}..."
    )
    print(f"[generate] SQLite: {args.root / 'data' / 'water_meters.db'}")
    print(f"[generate] 查询清单: {args.root / 'output' / 'queries.json'}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
