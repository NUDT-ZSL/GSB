"""验收自检：空值密集 / 全选 / 全不选 / 指定分片失败 / 三重计数核对 / 故障定位。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np

from .generator import generate_raw_job
from .pipeline import repo_root, run_mutation_drill, run_pipeline
from .scheduler import build_stage_plan, run_plan
from .storage import Storage

EXPECTED_COUNTS = {
    "T-001|ARR": 66,
    "T-001|TURN": 40,
    "T-002|ARR": 78,
    "T-002|DEP": 94,
    "T-003|TURN": 110,
    "T-003|ARR": 42,
    "T-004|TURN": 34,
    "T-004|DEPOT": 0,
    "T-005|DEP": 18,
    "T-005|ARR": 0,
}


class CheckList:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def add(self, check_id: str, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"id": check_id, "name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    @property
    def all_ok(self) -> bool:
        return all(check["ok"] for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {"all_ok": self.all_ok, "passed": sum(c["ok"] for c in self.checks),
                "total": len(self.checks), "checks": self.checks}


def run_acceptance(workdir: str | Path | None = None) -> dict[str, Any]:
    root = repo_root()
    work = Path(workdir) if workdir else root / "verify_work"
    work.mkdir(parents=True, exist_ok=True)
    config_path = root / "configs" / "sample_config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    verify_db = work / "verify.db"
    report_path = work / "verify_report.json"
    generated_dir = work / "generated"

    checks = CheckList()

    import sqlite3
    import sys

    checks.add(
        "ENV-01",
        "Python/NumPy/SQLite 运行环境",
        sys.version_info >= (3, 10) and np.__version__ and sqlite3.sqlite_version,
        f"python {sys.version.split()[0]}, numpy {np.__version__}, sqlite {sqlite3.sqlite_version}",
    )

    job1 = generate_raw_job(config, root / "schemas")
    job2 = generate_raw_job(config, root / "schemas")
    deterministic = json.dumps(job1.raw_blocks, ensure_ascii=False, sort_keys=True) == json.dumps(
        job2.raw_blocks, ensure_ascii=False, sort_keys=True
    )
    checks.add("GEN-01", "固定种子生成确定性列式块（两次生成完全一致）", deterministic,
               f"seed={job1.seed}, blocks={len(job1.raw_blocks)}")

    exp = job1.expectations
    counts_ok = exp["total_rows"] == 840 and exp["total_abnormal"] == 482 and (
        exp["counts_by_train_stage"] == EXPECTED_COUNTS
    )
    checks.add(
        "GEN-02",
        "样本规模与内嵌列车阶段预期计数（840 行 / 482 异常 / 10 个列车阶段）",
        counts_ok,
        f"rows={exp['total_rows']}, abnormal={exp['total_abnormal']}, counts={exp['counts_by_train_stage']}",
    )

    from .schema_catalog import SchemaCatalog

    catalog = SchemaCatalog.load(root / "schemas")
    diffs = catalog.schema_diff_records()
    diff_by_field = {row["canonical_field"]: row for row in diffs}
    naming_ok = (
        diff_by_field["train_id"]["v1_raw_name"] == "train_no"
        and diff_by_field["train_id"]["v2_raw_name"] == "train_id"
        and diff_by_field["train_id"]["v3_raw_name"] == "train_num"
        and diff_by_field["source"]["v1_encoding"] != diff_by_field["source"]["v2_encoding"]
        and diff_by_field["null_bitmap"]["v1_null_expr"] != diff_by_field["null_bitmap"]["v2_null_expr"]
        and diff_by_field["null_bitmap"]["v2_null_expr"] != diff_by_field["null_bitmap"]["v3_null_expr"]
    )
    codec_ok = (
        catalog.decode_source("v1", 2) == "BF"
        and catalog.decode_source("v2", "B") == "BF"
        and catalog.decode_source("v3", "BACKFILL") == "BF"
        and catalog.decode_null_mask("v1", 1 << 4) == 1 << 4
        and catalog.decode_null_mask("v2", "02") == 1 << 4
        and catalog.decode_null_mask("v3", ["metric"]) == 1 << 4
        and catalog.decode_source("v1", "B") == "UNK"
    )
    checks.add("SCH-01", "三版本命名/来源编码/空值位表达差异可读取且编解码一致",
                naming_ok and codec_ok,
                "v1 整型位图↔v2 反转十六进制↔v3 字段名清单均归一到统一位")

    blocks = catalog.normalize_all(job1.raw_blocks)
    block_by_id = {block.block_id: block for block in blocks}
    version_set = {block.schema_version for block in blocks}
    version_coverage = version_set == {"v1", "v2", "v3"}
    empty_block = block_by_id["BLK-08"]
    all_abn = block_by_id["BLK-02"]
    all_norm = block_by_id["BLK-10"]
    segment_ok = (
        empty_block.n == 0
        and all(row["abnormal"] for row in job1.expectations["rows"]["BLK-02"])
        and not any(row["abnormal"] for row in job1.expectations["rows"]["BLK-10"])
        and int(np.isnan(block_by_id["BLK-05"].cols["value"]).sum()) >= 10
    )
    inversion_ok = True
    inversion_detail = []
    for block in blocks:
        bf = block.cols["is_backfill"]
        event_seq = block.cols["event_seq"]
        if bf.any() and (~bf).any():
            if int(event_seq[bf].max()) >= int(event_seq[~bf].min()):
                inversion_ok = False
                inversion_detail.append(block.block_id)
    checks.add("GEN-03", "空块/全选块/全不选块/空值密集段/补传乱序结构齐备",
                version_coverage and segment_ok and inversion_ok,
                f"versions={sorted(version_set)}, 乱序违例块={inversion_detail}")

    verify_config = copy.deepcopy(config)
    verify_config["generated_dir"] = str(generated_dir)
    result = run_pipeline(
        verify_config,
        root=root,
        db_path=verify_db,
        report_path=report_path,
        raw_job=job1,
        write_generated=False,
        persist=True,
        run_schedule=True,
    )
    report = result.report

    order_ids = [item["level_id"] for item in report["selectivity_order"]]
    est_values = [item["estimated_selectivity"] for item in report["selectivity_order"]]
    order_ok = order_ids == ["L_SIGNAL", "L_SOURCE", "L_IDENTITY"] and est_values == sorted(est_values)
    checks.add("CAS-01", "谓词按估算选择率升序排列并生成初始选择向量",
                order_ok, f"order={list(zip(order_ids, [round(v, 3) for v in est_values]))}")

    checks.add("CAS-02", "每级位图字节数与行号位图一致（packed ceil(n/8)）",
                report["bitmap_byte_check"]["ok"],
                f"problems={report['bitmap_byte_check']['problems'][:3]}")

    comp = report["comparison"]
    checks.add(
        "CAS-03",
        "向量选择传播 vs 独立逐行重算：逐列车逐阶段计数与逐批逐级位图全部一致",
        comp["matched"] and not report["oracle_diffs"],
        f"diff_count={comp['diff_count']}, first_mismatch={comp['first_mismatch']}",
    )

    count_rows = report["counts"]
    triple_ok = all(row["oracle_match"] and row["reference_match"] for row in count_rows)
    checks.add(
        "CAS-04",
        "三向核对：向量路径 = 独立逐行重算 = 生成器内嵌预期（10 个列车阶段）",
        triple_ok and len(count_rows) == 10 and report["overall_ok"],
        "; ".join(f"{r['train_id']}/{r['stage']}={r['anomaly_count']}" for r in count_rows),
    )

    bf_check = report["backfill_preservation"]
    checks.add(
        "CAS-05",
        "补传行在正确级联链上不被误清位（预期异常补传行全部保留）",
        bf_check["ok"],
        f"expected={bf_check['backfill_abnormal_expected']}, preserved={bf_check['preserved']}, "
        f"mis_cleared={len(bf_check['mis_cleared'])}",
    )

    sweep = report["batch_sweeps"]
    status_map: dict[int, dict[str, int]] = {
        item["batch_size"]: item["status_counts"] for item in sweep
    }
    bs32 = next(item for item in sweep if item["batch_size"] == 32)
    blk08_batches = [b for b in bs32["batches"] if b["block_id"] == "BLK-08"]
    blk02_batches = [b for b in bs32["batches"] if b["block_id"] == "BLK-02"]
    blk10_batches = [b for b in bs32["batches"] if b["block_id"] == "BLK-10"]
    status_ok = (
        any(item["status_counts"]["empty"] > 0 for item in sweep)
        and any(item["status_counts"]["all_selected"] > 0 for item in sweep)
        and any(item["status_counts"]["none_selected"] > 0 for item in sweep)
        and len(blk08_batches) == 1 and blk08_batches[0]["status"] == "empty"
        and all(b["status"] == "all_selected" for b in blk02_batches)
        and all(b["status"] == "none_selected" for b in blk10_batches)
    )
    checks.add(
        "BAT-01",
        "批次状态区分空批/全选/全不选/部分，且 32/64/128 三档批规模复用同一列数据",
        status_ok and report["sweep_invariance"]["ok"],
        f"status={status_map}, invariance_ok={report['sweep_invariance']['ok']}",
    )

    schedule_reports = result.schedule_reports
    by_p = {report_item.partition_count: report_item for report_item in schedule_reports}
    oracle_plans = {plan["partition_count"]: plan for plan in exp["schedule"]["plans"]}
    sched_ok = True
    sched_detail = []
    for p_count, oracle_plan in oracle_plans.items():
        sched_report = by_p[int(p_count)]
        actual_rounds = [round_item.partitions for round_item in sched_report.retry_rounds]
        expected_rounds = [round_item["partitions"] for round_item in oracle_plan["retry_rounds"]]
        retries = sched_report.retries_per_task
        round_match = actual_rounds == expected_rounds
        status_match = sched_report.final_status == "success"
        sched_ok = sched_ok and round_match and status_match
        sched_detail.append(f"P={p_count} rounds={actual_rounds} (expect {expected_rounds}), retries={retries}")
    p8 = by_p[8]
    untouched_ok = True
    untouched_detail = []
    for task in p8.plan.tasks:
        task_id = task["task_id"]
        if task["stage"] != "cascade":
            continue
        attempts = [a for a in p8.attempts if a.task_id == task_id]
        success_attempts = [a for a in attempts if a.status == "success"]
        failed_attempts = [a for a in attempts if a.status == "failed"]
        partition = task["partition"]
        if partition not in (2, 5):
            if len(success_attempts) != 1 or failed_attempts:
                untouched_ok = False
                untouched_detail.append(task_id)
    checks.add(
        "SCHD-01",
        "分区数 4→8 重新切分；失败分片按事件只重试受影响范围，已完成分片不重跑",
        sched_ok and untouched_ok,
        "; ".join(sched_detail) + f"; 未受影响分片重复执行={untouched_detail}",
    )

    storage = result.storage
    assert storage is not None
    from .scheduler import InventoryItem

    inventory = [InventoryItem.from_dict(b) for b in report["blocks"]]
    resume_plan = build_stage_plan(result.report["job_id"], inventory, 8)
    resume_report = run_plan(
        resume_plan,
        config["scheduling"]["failure_events"],
        max_retries=int(config["scheduling"].get("max_retries", 3)),
        ledger=storage,
        run_id="RESUME-CHECK",
        resume=True,
    )
    all_task_ids = {task["task_id"] for task in resume_plan.tasks}
    resume_ok = set(resume_report.reused_tasks) == all_task_ids and not any(
        a.status == "failed" for a in resume_report.attempts
    )
    checks.add("SCHD-02", "断点续跑：SQLite 中已完成分片结果被复用，不重复执行",
                resume_ok, f"reused={len(resume_report.reused_tasks)}/{len(all_task_ids)}")

    db_counts = storage.query_counts(result.report["job_id"])
    db_levels = storage.query_levels(result.report["job_id"], "T-003", "TURN")
    db_retries_p8 = storage.query_retries(result.report["job_id"], partition_count=8)
    db_empty_batches = storage.query_batches(result.report["job_id"], "T-004", "DEPOT")
    db_diffs = storage.query_diffs(result.report["job_id"])
    db_ok = (
        len(db_counts) == 10
        and len(db_levels) == 3
        and [row["partitions"] for row in db_retries_p8] == [[2, 5], [5]]
        and any(row["status"] == "empty" for row in db_empty_batches)
        and db_diffs == []
    )
    checks.add("DB-01", "SQLite 持久化可按列车/阶段回看级别收缩、批次序列与重试范围",
                db_ok,
                f"counts={len(db_counts)}, levels(T-003/TURN)={len(db_levels)}, "
                f"retry_rounds P8={[r['partitions'] for r in db_retries_p8]}, diffs={len(db_diffs)}")

    drill = run_mutation_drill(verify_config, root=root, raw_job=job1)
    first = drill["first_mismatch"] or {}
    drill_ok = (
        not drill["matched"]
        and drill["first_level_id"] == "L_SOURCE"
        and bool(drill["first_batch_id"])
        and drill["mismatch_rows_are_backfill"] is True
        and first.get("block_id") == "BLK-01"
    )
    checks.add(
        "DIFF-01",
        "故障注入演练：L_SOURCE 清补传位被独立重算捕获，定位到首个不一致批号与过滤级",
        drill_ok,
        f"first_batch={first.get('batch_id')}, first_level={drill['first_level_id']}, "
        f"rows_are_backfill={drill['mismatch_rows_are_backfill']}, diffs={drill['diff_count']}",
    )

    result.close()

    summary = checks.to_dict()
    (work / "verify_report.json").write_text(
        json.dumps({"summary": summary, "mutation_drill": drill}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary
