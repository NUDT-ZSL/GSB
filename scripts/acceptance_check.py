#!/usr/bin/env python3
"""端到端验收脚本：构造人工错误调度、节点故障和变更后增量场景。

只使用 Python 标准库。运行：
    python3 scripts/acceptance_check.py
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_cli(*arguments: str) -> dict:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "archive_verify.py"), *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        print(completed.stdout)
        print(completed.stderr, file=sys.stderr)
        raise AssertionError(f"CLI 失败: {' '.join(arguments)} code={completed.returncode}")
    return json.loads(completed.stdout)


def run_checker(db: Path, batches: Path, replicas: Path) -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "coverage_checker.py"),
            "--batches", str(batches),
            "--replicas", str(replicas),
            "--db", str(db),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        print(completed.stdout)
        print(completed.stderr, file=sys.stderr)
        raise AssertionError("独立覆盖检查器发现差异或执行失败")
    return json.loads(completed.stdout)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="gsb-acceptance-") as temp_name:
        temp = Path(temp_name)
        batches_path = temp / "batches.json"
        replicas_path = temp / "replicas.json"
        tasks_path = temp / "tasks.json"
        events_path = temp / "events.json"
        db_path = temp / "acceptance.db"

        batches = [
            {"batch_id": "ACC-ROLLBACK", "title": "错误调度回滚案例", "declared_page_count": 4},
            {"batch_id": "ACC-MIGRATE", "title": "故障迁移缺口案例", "declared_page_count": 6},
            {"batch_id": "ACC-HEALTHY", "title": "健康对照", "declared_page_count": 3},
        ]
        replicas = [
            {"batch_id": "ACC-ROLLBACK", "cluster_id": "C-GOOD", "node_id": "N-G1", "pages": [1, 2, 3, 4], "change_event_id": "COPY-ACC-ROLLBACK-GOOD"},
            {"batch_id": "ACC-ROLLBACK", "cluster_id": "C-BAD", "node_id": "N-B1", "pages": [1, 2], "change_event_id": "COPY-ACC-ROLLBACK-BAD"},
            {"batch_id": "ACC-MIGRATE", "cluster_id": "C-OLD", "node_id": "N-O1", "pages": [1, 2, 3, 4, 5], "change_event_id": "COPY-ACC-MIGRATE-OLD"},
            {"batch_id": "ACC-MIGRATE", "cluster_id": "C-NEW", "node_id": "N-N1", "pages": [3, 4, 5, 6], "change_event_id": "COPY-ACC-MIGRATE-NEW-PARTIAL"},
            {"batch_id": "ACC-HEALTHY", "cluster_id": "C-HEALTH", "node_id": "N-H1", "pages": [1, 2, 3], "change_event_id": "COPY-ACC-HEALTH"},
        ]
        tasks = [
            {"task_id": "T-ACC-ROLLBACK-BAD", "batch_id": "ACC-ROLLBACK", "cluster_id": "C-BAD", "node_id": "N-B1", "status": "running", "progress_pages": 2},
            {"task_id": "T-ACC-MIGRATE-OLD", "batch_id": "ACC-MIGRATE", "cluster_id": "C-OLD", "node_id": "N-O1", "status": "running", "progress_pages": 6},
            {"task_id": "T-ACC-HEALTH-OK", "batch_id": "ACC-HEALTHY", "cluster_id": "C-HEALTH", "node_id": "N-H1", "status": "succeeded", "progress_pages": 3},
        ]
        events = [
            {"event_id": "EVT-ACC-BAD-FAIL", "event_type": "node_failure", "node_id": "N-B1", "cluster_id": "C-BAD", "status": "active", "occurred_at": "2026-12-06T09:00:00+08:00"},
            {"event_id": "EVT-ACC-OLD-FAIL", "event_type": "node_failure", "node_id": "N-O1", "cluster_id": "C-OLD", "status": "active", "occurred_at": "2026-12-06T09:05:00+08:00"},
        ]
        write_json(batches_path, batches)
        write_json(replicas_path, replicas)
        write_json(tasks_path, tasks)
        write_json(events_path, events)

        run_report = run_cli(
            "run",
            "--batches", str(batches_path),
            "--replicas", str(replicas_path),
            "--tasks", str(tasks_path),
            "--events", str(events_path),
            "--db", str(db_path),
        )
        summary = run_report["summary"]
        assert summary["batch_count"] == 3, summary
        assert summary["conflict_task_count"] == 2, summary
        assert summary["verdict_counts"]["PAUSE"] == 2, summary
        assert summary["recommendation_action_counts"] == {
            "ROLLBACK_COMPLETE_COPY": 1,
            "MIGRATE_HEALTHY_CLUSTER": 1,
        }, summary

        checker_report = run_checker(db_path, batches_path, replicas_path)
        assert checker_report["consistent"], checker_report

        rollback_view = run_cli("query", "--db", str(db_path), "--batch", "ACC-ROLLBACK", "--format", "json")
        rollback_owner = rollback_view["batch"]["owner_cluster_id"]
        rollback_task = rollback_view["task_findings"][0]
        rollback_rec = rollback_view["recommendation"]
        assert rollback_owner == "C-GOOD", rollback_view["batch"]
        assert rollback_task["verdict"] == "PAUSE", rollback_task
        assert rollback_rec["action"] == "ROLLBACK_COMPLETE_COPY", rollback_rec
        assert rollback_rec["target_cluster_id"] == "C-GOOD", rollback_rec

        migrate_view = run_cli("query", "--db", str(db_path), "--batch", "ACC-MIGRATE", "--format", "json")
        migrate_rec = migrate_view["recommendation"]
        assert migrate_view["batch"]["owner_cluster_id"] == "C-OLD", migrate_view["batch"]
        assert migrate_rec["action"] == "MIGRATE_HEALTHY_CLUSTER", migrate_rec
        assert migrate_rec["target_cluster_id"] == "C-NEW", migrate_rec
        assert migrate_rec["gap_pages"] == [1, 2], migrate_rec

        healthy_view = run_cli("query", "--db", str(db_path), "--batch", "ACC-HEALTHY", "--format", "json")
        assert healthy_view["recommendation"] is None, healthy_view
        assert healthy_view["task_findings"][0]["verdict"] == "CONTINUE", healthy_view

        # 变更后场景：删除健康对照、节点恢复、C-NEW 补齐完整副本、新增批次。
        batches = [batch for batch in batches if batch["batch_id"] != "ACC-HEALTHY"]
        batches.append({"batch_id": "ACC-ADDED", "title": "变更后新增批次", "declared_page_count": 2})
        replicas = [record for record in replicas if record["batch_id"] != "ACC-HEALTHY"]
        replicas.extend(
            [
                {"batch_id": "ACC-MIGRATE", "cluster_id": "C-NEW", "node_id": "N-N2", "pages": [1, 2, 3, 4, 5, 6], "change_event_id": "COPY-ACC-MIGRATE-COMPLETE"},
                {"batch_id": "ACC-ADDED", "cluster_id": "C-NEW", "node_id": "N-N2", "pages": [1, 2], "change_event_id": "COPY-ACC-ADDED"},
            ]
        )
        tasks = [task for task in tasks if task["batch_id"] != "ACC-HEALTHY"]
        tasks.append(
            {"task_id": "T-ACC-ADDED-OK", "batch_id": "ACC-ADDED", "cluster_id": "C-NEW", "node_id": "N-N2", "status": "running", "progress_pages": 2}
        )
        events.extend(
            [
                {"event_id": "EVT-ACC-BAD-RECOVER", "event_type": "node_recovery", "node_id": "N-B1", "cluster_id": "C-BAD", "status": "recovered", "occurred_at": "2026-12-06T10:00:00+08:00"},
                {"event_id": "EVT-ACC-OLD-RECOVER", "event_type": "node_recovery", "node_id": "N-O1", "cluster_id": "C-OLD", "status": "recovered", "occurred_at": "2026-12-06T10:05:00+08:00"},
            ]
        )
        write_json(batches_path, batches)
        write_json(replicas_path, replicas)
        write_json(tasks_path, tasks)
        write_json(events_path, events)

        inc_report = run_cli(
            "incremental-check",
            "--batches", str(batches_path),
            "--replicas", str(replicas_path),
            "--tasks", str(tasks_path),
            "--events", str(events_path),
            "--db", str(db_path),
            "--affected", "ACC-ROLLBACK,ACC-MIGRATE,ACC-ADDED,ACC-HEALTHY",
            "--trigger-event-id", "EVT-ACC-BAD-RECOVER",
            "--trigger-event-id", "COPY-ACC-MIGRATE-COMPLETE",
        )
        assert inc_report["comparison"]["status"] == "consistent", inc_report
        assert inc_report["applied"] is True, inc_report
        assert inc_report["deleted_affected_batch_ids"] == ["ACC-HEALTHY"], inc_report

        with sqlite3.connect(db_path) as db_conn:
            assert db_conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 3
            deleted_history = db_conn.execute(
                "SELECT COUNT(*) FROM change_history WHERE batch_id = 'ACC-HEALTHY' AND change_kind = 'batch_deleted'"
            ).fetchone()[0]
            assert deleted_history == 1

        updated_migrate = run_cli("query", "--db", str(db_path), "--batch", "ACC-MIGRATE", "--format", "json")
        assert updated_migrate["batch"]["owner_cluster_id"] == "C-NEW", updated_migrate["batch"]
        assert updated_migrate["batch"]["ownership_basis"] == "SINGLE_CLUSTER_FULL", updated_migrate["batch"]
        assert updated_migrate["recommendation"] is None, updated_migrate
        history_triggers = {
            trigger
            for item in updated_migrate["history"]
            for trigger in item.get("trigger_event_ids", [])
        }
        assert "COPY-ACC-MIGRATE-COMPLETE" in history_triggers, history_triggers

        updated_checker = run_checker(db_path, batches_path, replicas_path)
        assert updated_checker["consistent"], updated_checker

    print("ACCEPTANCE PASS: 错误调度、回滚、迁移缺口、健康排除、批次删除、恢复补齐、增量比对与独立检查均通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
