"""领域流程编排、阶段续算与可读报告。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable

from .actions import (
    ActionBudget,
    ActionPaused,
    action_count,
    action_details,
    apply_pending_actions,
)
from .comparison import comparisons_report, compute_comparisons
from .conflict import conflict_report, finalize_conflict_status, plan_conflicts
from .constants import (
    BUSINESS_ERRORS,
    DEFAULT_ARTIFACT_DIR,
    DEFAULT_DB,
    DEFAULT_FIXTURE_DIR,
    DEFAULT_SEED,
    PHASE_BOOTSTRAP,
    PHASE_COMPARE,
    PHASE_CONFLICT,
    PHASE_CONSISTENCY,
    PHASE_DIAGNOSE,
    PHASE_FINAL_CONSISTENCY,
    PHASE_INCREMENTAL_VERIFY,
    PHASE_INGEST,
    PHASE_ORDER,
    PHASE_READ_REPAIR,
    PHASE_RECOVERY,
    PHASE_WRITEBACK,
)
from .db import Database
from .diagnostics import (
    diagnose_records,
    diagnostics_report,
    record_after_read,
)
from .generator import ensure_fixture
from .ingest import ingest_fixtures
from .read_comparison import read_value_comparison
from .read_repair import plan_read_repairs, read_repair_report
from .recovery import (
    applied_recovery_scope,
    prepare_recovery,
    recovery_report,
    unaffected_state_check,
    verify_incremental,
)
from .util import stable_json, utc_now
from .writeback import check_consistency, consistency_report, plan_writebacks


class RunnerError(RuntimeError):
    pass


def _read_manifest(fixture_dir: str | Path) -> dict[str, Any]:
    path = Path(fixture_dir) / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _record_after_for_phase(db: Database, phase: str) -> None:
    sessions = db.query(
        "SELECT record_key, station_id, observed_at, session_id FROM read_sessions "
        "WHERE phase=? ORDER BY record_key",
        (phase,),
    )
    for session in sessions:
        stub = {
            "record_key": session["record_key"],
            "station_id": session["station_id"],
            "observed_at": session["observed_at"],
        }
        record_after_read(db, phase, str(session["session_id"]), stub)


class WeatherRepairRunner:
    def __init__(
        self,
        seed: int = DEFAULT_SEED,
        db_path: str | Path = DEFAULT_DB,
        fixture_dir: str | Path = DEFAULT_FIXTURE_DIR,
        artifact_dir: str | Path = DEFAULT_ARTIFACT_DIR,
        reset: bool = False,
        max_action_writes: int | None = None,
    ) -> None:
        self.seed = int(seed)
        self.db_path = Path(db_path)
        self.fixture_dir = Path(fixture_dir)
        self.artifact_dir = Path(artifact_dir)
        self.reset = reset
        self.budget = ActionBudget(max_action_writes)
        if max_action_writes is not None and max_action_writes < 0:
            raise ValueError("max_action_writes 不得为负数")
        if reset:
            self._reset_outputs()
        ensure_fixture(self.fixture_dir, self.seed)
        manifest = _read_manifest(self.fixture_dir)
        self.fixture_sha256 = str(manifest.get("input_sha256", ""))
        self.db = Database(self.db_path)
        stored_seed = self.db.get_meta("seed")
        if stored_seed is not None and int(stored_seed) != self.seed:
            self.db.close()
            raise RunnerError(
                f"数据库种子 {stored_seed} 与本次种子 {self.seed} 不一致；如需重置请使用 --reset"
            )
        stored_sha = self.db.get_meta("fixture_sha256")
        if stored_sha and self.fixture_sha256 and stored_sha != self.fixture_sha256:
            self.db.close()
            raise RunnerError("数据库已绑定不同输入摘要；如需重置请使用 --reset")
        self.started_at = utc_now()

    def _reset_outputs(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(self.db_path) + suffix)
            if target.exists():
                target.unlink()
        if self.artifact_dir.exists():
            shutil.rmtree(self.artifact_dir)
        manifest = self.fixture_dir / "manifest.json"
        if manifest.exists():
            try:
                generated_seed = int(
                    json.loads(manifest.read_text(encoding="utf-8")).get("seed", -1)
                )
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                generated_seed = -1
            if generated_seed != self.seed:
                shutil.rmtree(self.fixture_dir)

    def _execute_phase(
        self, phase: str, handler: Callable[[], int]
    ) -> tuple[str, int]:
        status = self.db.phase_status(phase)
        if status == "complete":
            return "complete", 0
        now = utc_now()
        with self.db.transaction() as connection:
            connection.execute(
                "UPDATE phases SET status='running', "
                "started_at=COALESCE(started_at, ?), last_error=NULL WHERE phase=?",
                (now, phase),
            )
        try:
            result_count = handler()
        except ActionPaused as exc:
            self.db.fail_phase(phase, f"paused: {exc}")
            return "paused", 0
        except Exception as exc:
            self.db.fail_phase(phase, f"{type(exc).__name__}: {exc}")
            raise
        with self.db.transaction() as connection:
            connection.execute(
                "UPDATE phases SET status='complete', completed_at=?, result_count=? "
                "WHERE phase=?",
                (utc_now(), result_count, phase),
            )
        return "complete", result_count

    def _phase_bootstrap(self) -> int:
        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO meta(key, value) VALUES('seed', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(self.seed),),
            )
            connection.execute(
                "INSERT INTO meta(key, value) VALUES('fixture_sha256', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (self.fixture_sha256,),
            )
            connection.execute(
                "INSERT INTO meta(key, value) VALUES('fixture_dir', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(self.fixture_dir),),
            )
        return 0

    def _phase_ingest(self) -> int:
        row = self.db.query_one("SELECT COUNT(*) AS c FROM versions")
        count = int(row["c"]) if row else 0
        if count == 0:
            report = ingest_fixtures(self.db, self.fixture_dir)
            return report.versions_accepted
        return count

    def _phase_compare(self) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM comparison_results WHERE phase=?", (PHASE_COMPARE,)
        )
        count = int(row["c"]) if row else 0
        if count == 0:
            count = len(compute_comparisons(self.db, PHASE_COMPARE))
        return count

    def _phase_diagnose(self) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM diagnostic_lists WHERE phase=?", (PHASE_DIAGNOSE,)
        )
        count = int(row["c"]) if row else 0
        if count == 0:
            groups = diagnose_records(
                self.db, PHASE_DIAGNOSE, session_reason="initial-read-before-repair"
            )
            count = len(groups)
        return count

    def _phase_read_repair(self) -> int:
        count = action_count(self.db, PHASE_READ_REPAIR)
        if count == 0:
            groups = diagnose_records(
                self.db, PHASE_DIAGNOSE, session_reason="initial-read-before-repair"
            )
            count = plan_read_repairs(self.db, PHASE_DIAGNOSE, PHASE_READ_REPAIR, groups)
        apply_pending_actions(self.db, PHASE_READ_REPAIR, self.budget)
        return action_count(self.db, PHASE_READ_REPAIR)

    def _phase_conflict(self) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM conflict_traces WHERE phase=?", (PHASE_CONFLICT,)
        )
        conflicts = int(row["c"]) if row else 0
        if conflicts == 0:
            groups = diagnose_records(
                self.db,
                "post_read_repair",
                session_reason="read-after-repair-before-conflict-resolution",
            )
            conflicts = plan_conflicts(
                self.db, "post_read_repair", PHASE_CONFLICT, groups
            )
        apply_pending_actions(self.db, PHASE_CONFLICT, self.budget)
        finalize_conflict_status(self.db, PHASE_CONFLICT)
        return conflict_report(self.db, PHASE_CONFLICT)["conflict_count"]

    def _phase_writeback(self) -> int:
        count = action_count(self.db, PHASE_WRITEBACK)
        if count == 0:
            groups = diagnose_records(
                self.db, "post_conflict", session_reason="writeback-verification"
            )
            count = plan_writebacks(self.db, "post_conflict", PHASE_WRITEBACK, groups)
        apply_pending_actions(self.db, PHASE_WRITEBACK, self.budget)
        return action_count(self.db, PHASE_WRITEBACK)

    def _phase_consistency(self) -> int:
        report = check_consistency(self.db, PHASE_CONSISTENCY)
        _record_after_for_phase(self.db, PHASE_DIAGNOSE)
        if not report["all_consistent"]:
            raise RunnerError(
                f"初始修复后一致性核对失败，差异 {report['failure_count']} 条"
            )
        return report["check_count"]

    def _phase_recovery(self) -> int:
        prep = prepare_recovery(self.db)
        affected, _ = applied_recovery_scope(self.db)
        if not affected:
            affected = set(prep["affected_keys"])
        compute_comparisons(self.db, "recovery_compare", record_filter=affected)
        groups = diagnose_records(
            self.db,
            "recovery_diagnose",
            affected,
            session_reason="recovery-read-before-repair",
        )
        if action_count(self.db, "recovery_read_repair") == 0:
            plan_read_repairs(
                self.db, "recovery_diagnose", "recovery_read_repair", groups
            )
        apply_pending_actions(self.db, "recovery_read_repair", self.budget)

        groups = diagnose_records(
            self.db,
            "recovery_post_repair",
            affected,
            session_reason="recovery-read-after-read-repair",
        )
        trace_row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM conflict_traces WHERE phase='recovery_conflict'"
        )
        if not trace_row or int(trace_row["c"]) == 0:
            plan_conflicts(
                self.db, "recovery_post_repair", "recovery_conflict", groups
            )
        apply_pending_actions(self.db, "recovery_conflict", self.budget)
        finalize_conflict_status(self.db, "recovery_conflict")

        groups = diagnose_records(
            self.db,
            "recovery_post_conflict",
            affected,
            session_reason="recovery-writeback-verification",
        )
        if action_count(self.db, "recovery_writeback") == 0:
            plan_writebacks(
                self.db, "recovery_post_conflict", "recovery_writeback", groups
            )
        apply_pending_actions(self.db, "recovery_writeback", self.budget)
        _record_after_for_phase(self.db, "recovery_diagnose")
        return len(affected)

    def _phase_incremental_verify(self) -> int:
        affected, target_by_key = applied_recovery_scope(self.db)
        verification = verify_incremental(self.db, affected, target_by_key)
        unaffected = unaffected_state_check(self.db, affected)
        with self.db.transaction() as connection:
            connection.execute(
                "INSERT INTO meta(key, value) VALUES('unaffected_state_check', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (stable_json(unaffected),),
            )
        if not verification["all_equal"]:
            raise RunnerError(
                "增量与全量重算不一致："
                f"{verification['record_count'] - verification['signature_equal_count']} 条签名差异"
            )
        if not unaffected["unchanged"] or not unaffected["history_unchanged"]:
            raise RunnerError(
                "未受影响时段被改动："
                f"{len(unaffected['changed_rows'])} 行状态, "
                f"{len(unaffected['changed_history_records'])} 条版本历史"
            )
        return verification["record_count"]

    def _phase_final_consistency(self) -> int:
        report = check_consistency(self.db, PHASE_FINAL_CONSISTENCY)
        if not report["all_consistent"]:
            raise RunnerError(
                f"最终一致性核对失败，差异 {report['failure_count']} 条"
            )
        return report["check_count"]

    def run(self) -> dict[str, Any]:
        handlers = {
            PHASE_BOOTSTRAP: self._phase_bootstrap,
            PHASE_INGEST: self._phase_ingest,
            PHASE_COMPARE: self._phase_compare,
            PHASE_DIAGNOSE: self._phase_diagnose,
            PHASE_READ_REPAIR: self._phase_read_repair,
            PHASE_CONFLICT: self._phase_conflict,
            PHASE_WRITEBACK: self._phase_writeback,
            PHASE_CONSISTENCY: self._phase_consistency,
            PHASE_RECOVERY: self._phase_recovery,
            PHASE_INCREMENTAL_VERIFY: self._phase_incremental_verify,
            PHASE_FINAL_CONSISTENCY: self._phase_final_consistency,
        }
        paused_at: str | None = None
        run_error: str | None = None
        try:
            for phase in PHASE_ORDER:
                status, _ = self._execute_phase(phase, handlers[phase])
                if status == "paused":
                    paused_at = phase
                    break
        except Exception as exc:
            run_error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            report = self.build_report(paused_at=paused_at, run_error=run_error)
            self.write_artifacts(report)
        return report

    def build_report(
        self, paused_at: str | None = None, run_error: str | None = None
    ) -> dict[str, Any]:
        phase_rows = self.db.query("SELECT * FROM phases ORDER BY phase")
        phases = {
            str(row["phase"]): {
                "status": row["status"],
                "started_at": row["started_at"],
                "completed_at": row["completed_at"],
                "last_error": row["last_error"],
                "result_count": int(row["result_count"]),
            }
            for row in phase_rows
        }
        ingest_row = self.db.get_meta("ingest_report")
        ingest = json.loads(ingest_row) if ingest_row else {}
        initial_diag = diagnostics_report(self.db, PHASE_DIAGNOSE)
        repair = read_repair_report(self.db, PHASE_READ_REPAIR)
        conflicts = conflict_report(self.db, PHASE_CONFLICT)
        consistency_before = consistency_report(self.db, PHASE_CONSISTENCY)
        consistency_final = consistency_report(self.db, PHASE_FINAL_CONSISTENCY)
        before_after = read_value_comparison(self.db, PHASE_DIAGNOSE)
        recovery_values = read_value_comparison(self.db, "recovery_diagnose")
        recovery = recovery_report(self.db)
        recovery_repair = read_repair_report(self.db, "recovery_read_repair")
        recovery_conflicts = conflict_report(self.db, "recovery_conflict")
        recovery_merge_writebacks = action_details(self.db, "recovery_conflict")
        recovery_additional_writebacks = action_details(self.db, "recovery_writeback")
        recovery_comparisons = comparisons_report(self.db, "recovery_compare")
        unaffected_row = self.db.get_meta("unaffected_state_check")
        unaffected = json.loads(unaffected_row) if unaffected_row else {}
        writebacks = action_details(self.db, PHASE_WRITEBACK)
        merge_writebacks = action_details(self.db, PHASE_CONFLICT)
        version_row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM versions WHERE origin='write'"
        )
        derived_row = self.db.query_one(
            "SELECT COUNT(*) AS c FROM versions WHERE origin='merge'"
        )
        rejection_rows = self.db.query(
            "SELECT error_code, COUNT(*) AS c FROM rejected_versions GROUP BY error_code"
        )
        rejection_counts = {
            str(row["error_code"]): int(row["c"]) for row in rejection_rows
        }
        total_actions = self.db.query_one("SELECT COUNT(*) AS c FROM repair_actions")
        applied_actions = self.db.query_one(
            "SELECT COUNT(*) AS c FROM repair_actions WHERE status='applied'"
        )
        all_complete = all(item["status"] == "complete" for item in phases.values())
        report = {
            "generated_at": utc_now(),
            "seed": self.seed,
            "db_path": str(self.db_path),
            "fixture_dir": str(self.fixture_dir),
            "artifact_dir": str(self.artifact_dir),
            "fixture_sha256": self.fixture_sha256,
            "paused_at": paused_at,
            "run_error": run_error,
            "all_phases_complete": all_complete,
            "phases": phases,
            "business_error_codes": BUSINESS_ERRORS,
            "summary": {
                "accepted_write_versions": int(version_row["c"]) if version_row else 0,
                "derived_merge_versions": int(derived_row["c"]) if derived_row else 0,
                "rejection_counts": rejection_counts,
                "comparison_count": comparisons_report(self.db)["comparison_count"],
                "initial_lagging": initial_diag.get("lagging_count", 0),
                "initial_concurrent": initial_diag.get("concurrent_count", 0),
                "initial_unreadable": initial_diag.get("unreadable_count", 0),
                "read_repairs": repair["repair_count"],
                "conflicts": conflicts["conflict_count"],
                "conflict_replica_writebacks": len(merge_writebacks),
                "recovery_read_repairs": recovery_repair["repair_count"],
                "recovery_comparison_count": recovery_comparisons["comparison_count"],
                "recovery_conflicts": recovery_conflicts["conflict_count"],
                "recovery_conflict_writebacks": len(recovery_merge_writebacks),
                "additional_writebacks": len(writebacks),
                "total_actions": int(total_actions["c"]) if total_actions else 0,
                "applied_actions": int(applied_actions["c"]) if applied_actions else 0,
                "consistency_before_recovery_ok": consistency_before["all_consistent"],
                "recovery_affected_records": recovery["incremental_verification"][
                    "affected_record_count"
                ],
                "incremental_full_equal": recovery["incremental_verification"][
                    "all_equal"
                ],
                "unaffected_unchanged": unaffected.get("unchanged", False),
                "final_consistency_ok": consistency_final["all_consistent"],
            },
            "validation": ingest,
            "comparisons": comparisons_report(self.db),
            "read_diagnostics": initial_diag,
            "read_repair": repair,
            "conflict_resolution": conflicts,
            "writeback": {
                "merge_writeback_actions": merge_writebacks,
                "additional_writeback_actions": writebacks,
            },
            "consistency_before_recovery": consistency_before,
            "read_value_comparison": before_after,
            "recovery": recovery,
            "recovery_comparisons": recovery_comparisons,
            "recovery_read_repair": recovery_repair,
            "recovery_conflict_resolution": recovery_conflicts,
            "recovery_writeback": {
                "merge_writeback_actions": recovery_merge_writebacks,
                "additional_writeback_actions": recovery_additional_writebacks,
            },
            "recovery_read_value_comparison": recovery_values,
            "incremental_verification": recovery["incremental_verification"],
            "unaffected_state_check": unaffected,
            "consistency_final": consistency_final,
        }
        return report

    def write_artifacts(self, report: dict[str, Any]) -> dict[str, str]:
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        payloads = {
            "report.json": report,
            "input_validation.json": report["validation"],
            "comparisons.json": report["comparisons"],
            "read_diagnostics.json": report["read_diagnostics"],
            "read_repair.json": report["read_repair"],
            "conflict_resolution.json": report["conflict_resolution"],
            "writeback.json": report["writeback"],
            "consistency_before_recovery.json": report["consistency_before_recovery"],
            "read_value_comparison.json": report["read_value_comparison"],
            "recovery.json": report["recovery"],
            "recovery_comparisons.json": report["recovery_comparisons"],
            "recovery_read_repair.json": report["recovery_read_repair"],
            "recovery_conflict_resolution.json": report[
                "recovery_conflict_resolution"
            ],
            "recovery_writeback.json": report["recovery_writeback"],
            "recovery_read_value_comparison.json": report[
                "recovery_read_value_comparison"
            ],
            "incremental_verification.json": report["incremental_verification"],
            "unaffected_state_check.json": report["unaffected_state_check"],
            "consistency_final.json": report["consistency_final"],
        }
        paths: dict[str, str] = {}
        for filename, payload in payloads.items():
            path = self.artifact_dir / filename
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            paths[filename] = str(path)
        return paths

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "WeatherRepairRunner":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()


def run_demo(
    seed: int = DEFAULT_SEED,
    db_path: str | Path = DEFAULT_DB,
    fixture_dir: str | Path = DEFAULT_FIXTURE_DIR,
    artifact_dir: str | Path = DEFAULT_ARTIFACT_DIR,
    reset: bool = False,
    max_action_writes: int | None = None,
) -> dict[str, Any]:
    with WeatherRepairRunner(
        seed=seed,
        db_path=db_path,
        fixture_dir=fixture_dir,
        artifact_dir=artifact_dir,
        reset=reset,
        max_action_writes=max_action_writes,
    ) as runner:
        return runner.run()
