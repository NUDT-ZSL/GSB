"""运行编排：恢复 -> 逐动作两阶段提交 -> 出账。"""

from __future__ import annotations

import time

from .kernel import HandoffKernel, TxnInjectedError, utc_now
from .models import BuiltAction, STAGE_VALIDATE
from .recovery import recover
from .reports import build_all_reports, write_reports


def run(db_path: str, actions: list[BuiltAction], kernel: HandoffKernel,
        report_dir: str, mode: str = "RUN",
        pause_after: int | None = None,
        pause_seconds: float = 0.0) -> dict:
    conn = kernel.conn
    prior = [row["action_id"] for row in conn.execute(
        "SELECT action_id FROM action_status ORDER BY action_id")]
    conn.execute(
        "INSERT INTO runs(started_at, mode, resumed_from, recovered,"
        " exit_note) VALUES (?, ?, ?, ?, ?)",
        (utc_now(), mode, ",".join(prior), "0", None))
    run_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.commit()

    recovery_summary = recover(conn)
    crashed_runs = conn.execute(
        "SELECT id FROM runs WHERE exit_note IS NULL ORDER BY id"
    ).fetchall()
    for row in crashed_runs:
        conn.execute("UPDATE runs SET exit_note=? WHERE id=?",
                     ("INTERRUPTED_BY_SIGNAL", row["id"]))
    conn.execute("UPDATE runs SET recovered=? WHERE id=?",
                 (str(len(recovery_summary["repairs"])), run_id))
    conn.commit()

    finalized = kernel.finalized_ids()
    processed_after_recovery = 0
    for action in actions:
        if action.action_id in finalized:
            continue
        if pause_after is not None and processed_after_recovery >= pause_after:
            if pause_seconds > 0:
                # 暂停窗口内可由外部发送 SIGTERM，观察中断后重启恢复
                time.sleep(pause_seconds)
            conn.execute(
                "UPDATE runs SET exit_note=? WHERE id=?",
                (f"PAUSE_AFTER_{pause_after}", run_id))
            conn.commit()
            break
        try:
            if not action.valid:
                kernel.mark_invalid(action)
                continue
            kernel.stage_action(action)
            ok, reason = kernel.validate_staging(action.action_id)
            if not ok:
                kernel.rollback_action(
                    action.action_id, STAGE_VALIDATE, reason)
                continue
            kernel.commit_action(action.action_id)
        except TxnInjectedError as exc:
            # ERROR 注入与 CRASH 语义一致：不在进程内收尾，
            # 已触发记录保证重启后该动作按重放流程重新执行
            kernel.conn.commit()
            raise
        finally:
            conn.commit()
        processed_after_recovery += 1

    conn.execute("UPDATE runs SET exit_note=? WHERE id=?",
                 ("COMPLETED" if pause_after is None
                  else f"PAUSE_AFTER_{pause_after}", run_id))
    conn.commit()
    reports = build_all_reports(conn, actions, recovery_summary)
    paths = write_reports(report_dir, reports)
    return {"reports": paths, "recovery": recovery_summary, "run_id": run_id}

