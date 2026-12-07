"""SQLite 检查点、断点续算一致性与独立全量合并器验收测试。"""

import sqlite3

from arbiter.pipeline import consistency_check, run_pipeline, write_report
from tests.reference_merger import reference_run


def test_resume_matches_full_run_field_by_field(workspace):
    full = run_pipeline(
        workspace["input_dir"], workspace["rules_dir"], workspace["db"], fresh=True
    )
    # 在不同中断点续算，结果都必须与全量重跑逐字段一致。
    for stop_after in (1, 3, 5):
        import os

        if os.path.exists(workspace["db"]):
            os.remove(workspace["db"])
        run_pipeline(
            workspace["input_dir"],
            workspace["rules_dir"],
            workspace["db"],
            stop_after=stop_after,
            fresh=True,
        )
        resumed = run_pipeline(
            workspace["input_dir"], workspace["rules_dir"], workspace["db"], fresh=False
        )
        check = consistency_check(full, resumed)
        assert check["identical"] is True, check["mismatches"]
        assert resumed["resume_check"]["resumed_from_round"] == stop_after
        assert resumed["resume_check"]["final_round"] == len(full["merge_schedule"]["merged_order"])


def test_checkpoint_persists_all_phases(workspace):
    run_pipeline(
        workspace["input_dir"],
        workspace["rules_dir"],
        workspace["db"],
        stop_after=2,
        fresh=True,
    )
    conn = sqlite3.connect(workspace["db"])
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "meta",
        "graph_nodes",
        "graph_edges",
        "cycles",
        "merge_log",
        "blocked",
        "root_causes",
        "promotions",
    } <= tables
    merge_rows = conn.execute("SELECT COUNT(*) FROM merge_log").fetchone()[0]
    assert merge_rows == 2
    node_rows = conn.execute("SELECT COUNT(*) FROM graph_nodes").fetchone()[0]
    assert node_rows == 19
    pending = conn.execute("SELECT value FROM meta WHERE key='pending_batches'").fetchone()[0]
    assert "B06" in pending and "B07" in pending
    conn.close()

    # 续算后 merge_log 应补全到与全量一致的轮数。
    resumed = run_pipeline(
        workspace["input_dir"], workspace["rules_dir"], workspace["db"], fresh=False
    )
    assert resumed["merge_schedule"]["pending_batches"] == ["B06", "B07"]
    conn = sqlite3.connect(workspace["db"])
    final_rows = conn.execute("SELECT COUNT(*) FROM merge_log").fetchone()[0]
    conn.close()
    assert final_rows == len(resumed["merge_schedule"]["merged_order"])


def test_report_written_and_reloadable(workspace):
    report = run_pipeline(
        workspace["input_dir"], workspace["rules_dir"], workspace["db"], fresh=True
    )
    write_report(report, workspace["report"])
    import json

    with open(workspace["report"], encoding="utf-8") as handle:
        loaded = json.load(handle)
    assert loaded["merge_schedule"]["merged_order"] == report["merge_schedule"]["merged_order"]


def test_independent_reference_merger_agrees(workspace):
    report = run_pipeline(
        workspace["input_dir"], workspace["rules_dir"], workspace["db"], fresh=True
    )
    reference = reference_run(workspace["input_dir"], workspace["rules_dir"])

    assert reference["cyclic_batches"] == report["cycle_detection"]["cyclic_batches"]
    assert reference["merged_order"] == report["merge_schedule"]["merged_order"]

    for round_record, reference_record in zip(report["merge_schedule"]["rounds"], reference["rounds"]):
        assert round_record["batch_id"] == reference_record["batch_id"]
        assert round_record["score"] == reference_record["score"]
        assert round_record["ready_time"] == reference_record["ready_time"]
        assert round_record["waited_rounds"] == reference_record["waited_rounds"]

    for name, item in reference["unified_artifacts"].items():
        actual = next(artifact for artifact in report["unified_artifacts"] if artifact["name"] == name)
        assert actual["final_version"] == item["final_version"]
        assert list(actual["source_batches"]) == item["source_batches"]
        assert actual["conflict"] == item["conflict"]

    for name, item in reference["promotions"].items():
        actual = next(verdict for verdict in report["promotion_ledger"] if verdict["artifact"] == name)
        assert actual["promoted"] == item["promoted"]
        assert actual["rule_id"] == item["rule_id"]


def test_fixed_seed_fixtures_are_stable(workspace):
    from scripts.generate_fixtures import build_manifests

    regenerated = {item["batch_id"]: item for item in build_manifests()}
    for batch_id, manifest in workspace["manifests"].items():
        assert manifest == regenerated[batch_id]
