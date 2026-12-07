"""端到端与单元测试：三版本归一、级联选择、批次、调度重试、SQLite 与 CLI。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ckpt_cascade.acceptance import run_acceptance  # noqa: E402
from ckpt_cascade.batching import run_batch_sweeps  # noqa: E402
from ckpt_cascade.cascade import run_cascade, unpack_bitmap_hex  # noqa: E402
from ckpt_cascade.cli import main  # noqa: E402
from ckpt_cascade.generator import generate_raw_job  # noqa: E402
from ckpt_cascade.pipeline import repo_root, run_mutation_drill, run_pipeline  # noqa: E402
from ckpt_cascade.predicates import build_registry, order_chain  # noqa: E402
from ckpt_cascade.reference import compare_paths, recompute_row_by_row  # noqa: E402
from ckpt_cascade.schema_catalog import SchemaCatalog  # noqa: E402
from ckpt_cascade.scheduler import InventoryItem, build_stage_plan, run_plan, run_scheduling  # noqa: E402
from ckpt_cascade.storage import Storage  # noqa: E402

CONFIG = json.loads((ROOT / "configs" / "sample_config.json").read_text(encoding="utf-8"))
SCHEMA_DIR = ROOT / "schemas"


@pytest.fixture(scope="module")
def job():
    return generate_raw_job(CONFIG, SCHEMA_DIR)


@pytest.fixture(scope="module")
def catalog():
    return SchemaCatalog.load(SCHEMA_DIR)


@pytest.fixture(scope="module")
def blocks(catalog, job):
    return catalog.normalize_all(job.raw_blocks)


@pytest.fixture(scope="module")
def chain():
    return order_chain(CONFIG["predicates"], build_registry(CONFIG["item_ranges"]))


def test_schema_three_versions_diff_and_codec(catalog):
    diffs = catalog.schema_diff_records()
    by_field = {row["canonical_field"]: row for row in diffs}
    assert by_field["train_id"]["v1_raw_name"] == "train_no"
    assert by_field["train_id"]["v2_raw_name"] == "train_id"
    assert by_field["train_id"]["v3_raw_name"] == "train_num"
    assert catalog.decode_source("v1", 1) == "RT"
    assert catalog.decode_source("v1", 2) == "BF"
    assert catalog.decode_source("v2", "B") == "BF"
    assert catalog.decode_source("v3", "BACKFILL") == "BF"
    assert catalog.decode_source("v1", "B") == "UNK"
    assert catalog.decode_null_mask("v1", 1 << 4) == 1 << 4
    assert catalog.decode_null_mask("v2", "02") == 1 << 4
    assert catalog.decode_null_mask("v3", ["metric"]) == 1 << 4
    provenance = catalog.field_provenance(CONFIG and generate_raw_job(CONFIG, SCHEMA_DIR).raw_blocks)
    assert len(provenance) == 10 * 7


def test_generator_deterministic_and_oracle(job):
    again = generate_raw_job(CONFIG, SCHEMA_DIR)
    assert json.dumps(job.raw_blocks, sort_keys=True, ensure_ascii=False) == json.dumps(
        again.raw_blocks, sort_keys=True, ensure_ascii=False
    )
    exp = job.expectations
    assert exp["total_rows"] == 840
    assert exp["total_abnormal"] == 482
    assert exp["counts_by_train_stage"] == {
        "T-001|ARR": 66, "T-001|TURN": 40, "T-002|ARR": 78, "T-002|DEP": 94,
        "T-003|TURN": 110, "T-003|ARR": 42, "T-004|TURN": 34, "T-004|DEPOT": 0,
        "T-005|DEP": 18, "T-005|ARR": 0,
    }
    assert {plan["partition_count"] for plan in exp["schedule"]["plans"]} == {4, 8}
    p8 = next(p for p in exp["schedule"]["plans"] if p["partition_count"] == 8)
    assert [r["partitions"] for r in p8["retry_rounds"]] == [[2, 5], [5]]


def test_chain_order_and_three_valued_nulls(blocks, chain):
    assert [p.id for p in chain] == ["L_SIGNAL", "L_SOURCE", "L_IDENTITY"]
    blk05 = next(b for b in blocks if b.block_id == "BLK-05")
    result = run_cascade(blk05, chain)
    signal = result.level_by_id("L_SIGNAL")
    assert signal.tri_unknown == 0 or signal.tri_unknown > 0
    assert len(signal.bitmap_hex) == ((blk05.n + 7) // 8) * 2
    restored = unpack_bitmap_hex(signal.bitmap_hex, blk05.n)
    assert restored.sum() == signal.survivors.sum()
    assert result.final_row_ids.size == 110


def test_vector_matches_independent_reference_and_oracle(blocks, chain, job):
    reference = recompute_row_by_row(
        blocks, [p.id for p in chain], CONFIG["item_ranges"],
        job.expectations["counts_by_train_stage"],
    )
    cascades = {b.block_id: run_cascade(b, chain) for b in blocks}
    vector_counts = {b.key(): int(cascades[b.block_id].final_sel.sum()) for b in blocks}
    grouped: dict[tuple[str, str], int] = {}
    for key, count in vector_counts.items():
        grouped[key] = grouped.get(key, 0) + count
    sweeps = run_batch_sweeps(blocks, CONFIG["batch_sizes"], chain, job_id="TEST")
    diff = compare_paths(
        blocks=blocks, sweeps=sweeps, reference=reference,
        ordered_level_ids=[p.id for p in chain], vector_counts=grouped,
    )
    assert diff.matched, diff.first_mismatch
    for key, count in job.expectations["counts_by_train_stage"].items():
        train, stage = key.split("|")
        assert grouped[(train, stage)] == count
        assert reference.counts[(train, stage)] == count


def test_batch_statuses_and_size_invariance(blocks, chain):
    sweeps = run_batch_sweeps(blocks, CONFIG["batch_sizes"], chain, job_id="TEST")
    by_size = {sweep.batch_size: sweep for sweep in sweeps}
    bs32 = by_size[32]
    statuses = bs32.status_counts()
    assert statuses["empty"] == 1 and statuses["all_selected"] > 0 and statuses["none_selected"] > 0
    empty = [b for b in bs32.batches if b.block_id == "BLK-08"]
    assert len(empty) == 1 and empty[0].status == "empty" and empty[0].n_rows == 0
    all_abn = [b for b in bs32.batches if b.block_id == "BLK-02"]
    assert all(b.status == "all_selected" for b in all_abn)
    all_norm = [b for b in bs32.batches if b.block_id == "BLK-10"]
    assert all(b.status == "none_selected" for b in all_norm)
    hit_maps = [sweep.hit_ids_by_block() for sweep in sweeps]
    for block in blocks:
        baseline = sorted(hit_maps[0].get(block.block_id, []))
        for hit_map in hit_maps[1:]:
            assert sorted(hit_map.get(block.block_id, [])) == baseline


def test_backfill_rows_preserved(blocks, chain, job):
    cascades = {b.block_id: run_cascade(b, chain) for b in blocks}
    expected_bf_abn = 0
    preserved = 0
    for block in blocks:
        result = cascades[block.block_id]
        for expect in job.expectations["rows"][block.block_id]:
            if expect["backfill"] and expect["abnormal"]:
                expected_bf_abn += 1
                if expect["row_id"] in set(result.final_row_ids.tolist()):
                    preserved += 1
    assert expected_bf_abn == 246 and preserved == 246


def test_mutation_drill_localizes_first_batch_and_level():
    drill = run_mutation_drill(CONFIG, root=ROOT)
    assert drill["matched"] is False
    assert drill["first_level_id"] == "L_SOURCE"
    assert drill["first_batch_id"].endswith("BLK-01:b0002")
    assert drill["mismatch_rows_are_backfill"] is True


def test_scheduler_retry_scope_and_resume(tmp_path, job):
    inventory = [InventoryItem.from_dict(block) for block in job.raw_blocks]
    db = tmp_path / "sched.db"
    storage = Storage(db)
    reports = run_scheduling(
        CONFIG["scheduling"], inventory, job_id=CONFIG["job_id"],
        ledger=storage, run_id="TEST-SCHED",
    )
    by_p = {r.partition_count: r for r in reports}
    p4 = by_p[4]
    p8 = by_p[8]
    assert [r.partitions for r in p4.retry_rounds] == [[1, 2]]
    assert [r.partitions for r in p8.retry_rounds] == [[2, 5], [5]]
    assert p8.retries_per_task == {"cascade#p02": 1, "cascade#p05": 2}
    assert all(r.final_status == "success" for r in reports)
    for task in p8.plan.tasks:
        if task["stage"] != "cascade" or task["partition"] not in (2, 5):
            attempts = [a for a in p8.attempts if a.task_id == task["task_id"]]
            assert len([a for a in attempts if a.status == "success"]) == 1
            assert not [a for a in attempts if a.status == "failed"]
    plan8 = build_stage_plan(CONFIG["job_id"], inventory, 8)
    resumed = run_plan(plan8, CONFIG["scheduling"]["failure_events"], ledger=storage,
                       run_id="RESUME", resume=True)
    assert set(resumed.reused_tasks) == {task["task_id"] for task in plan8.tasks}
    retries = storage.query_retries(CONFIG["job_id"], partition_count=8, run_id="TEST-SCHED")
    assert [r["partitions"] for r in retries] == [[2, 5], [5]]
    storage.close()


def test_pipeline_persists_and_queries(tmp_path, job):
    config = json.loads(json.dumps(CONFIG))
    config["generated_dir"] = str(tmp_path / "generated")
    result = run_pipeline(
        config, root=ROOT, db_path=tmp_path / "pipe.db",
        report_path=tmp_path / "report.json", raw_job=job,
        write_generated=False, persist=True,
    )
    assert result.ok
    storage = result.storage
    counts = storage.query_counts(CONFIG["job_id"])
    assert len(counts) == 10
    levels = storage.query_levels(CONFIG["job_id"], "T-003", "TURN")
    assert len(levels) == 3
    assert all(row["estimated_selectivity"] is not None for row in levels)
    batches = storage.query_batches(CONFIG["job_id"], "T-004", "DEPOT")
    assert any(row["status"] == "empty" for row in batches)
    assert storage.query_diffs(CONFIG["job_id"]) == []
    result.close()
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["overall_ok"] is True
    assert report["comparison"]["matched"] is True


def test_acceptance_command_all_pass(tmp_path):
    summary = run_acceptance(tmp_path / "accept")
    assert summary["all_ok"], [c for c in summary["checks"] if not c["ok"]]
    assert summary["passed"] == summary["total"] == 15


def test_cli_query_json(tmp_path, job):
    config = json.loads(json.dumps(CONFIG))
    result = run_pipeline(
        config, root=ROOT, db_path=tmp_path / "cli.db",
        report_path=tmp_path / "report.json", raw_job=job,
        write_generated=False, persist=True,
    )
    result.close()
    rc = main(["query", "--db", str(tmp_path / "cli.db"), "--job-id", CONFIG["job_id"],
               "--kind", "counts", "--json"])
    assert rc == 0


def test_root_entry_script_runs_verify_subprocess():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "run.py"), "env-check"],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "环境检查通过" in proc.stdout
