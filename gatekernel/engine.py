"""Gate release adjudication kernel.

The engine executes an annotated gate release script against a real local
SQLite database (schema + seed from the sample inputs). It keeps an explicit
before-image journal so that a rollback to a team savepoint can undo statements
in reverse order, restore savepoint-baseline row versions (including rows
modified multiple times inside the interval) and release only the locks owned
by the target savepoint and its descendants.

The kernel's own rollback is compensation-based and fully audited; the
independent reference executor (``tools/reference_exec.py``) instead drives
SQLite native SAVEPOINTs, giving a separate implementation path for
acceptance cross-checks.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from .canonical import (
    canonical_json,
    dump_all_tables,
    fingerprint,
    primary_key_columns,
    table_names,
)
from .case import Case
from .errors import E_INTERNAL, GateKernelError, InjectedFailure, SavepointError
from .locks import LockManager
from .script import build_plan, descendant_names
from .views import capture_views, diff_views, view_diff_key_set


class GateKernel:
    def __init__(self, case: Case, database_path: str | Path, *, run_id: str = "run-1") -> None:
        self.case = case
        self.run_id = run_id
        self.database_path = str(Path(database_path).resolve())
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        if Path(self.database_path).exists():
            Path(self.database_path).unlink()

        self.conn = sqlite3.connect(self.database_path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = DELETE")
        self.conn.executescript(case.schema_sql)
        if case.seed_sql:
            self.conn.executescript(case.seed_sql)

        # Structural parse happens before any execution: a bad script raises
        # E_SAVEPOINT and the caller never gets a live kernel state. Close the
        # materialized connection while unwinding the failed construction.
        try:
            self.plan = build_plan(case.script)
            self.drift = None
            if case.drift_baseline_script is not None:
                from .script import compare_scripts

                self.drift = compare_scripts(case.drift_baseline_script, case.script)
        except BaseException:
            self.conn.close()
            raise

        self.lock_mgr = LockManager(case.session_owner)
        self._injection_index: dict[tuple[str, str], dict[str, Any]] = {}
        for injection in case.injections:
            key = (str(injection["step_id"]), str(injection.get("timing", "before")))
            self._injection_index[key] = injection
        self._consumed_injections: set[str] = set()
        self._consumed_concurrent: set[str] = set()

        self._stack: list[dict[str, Any]] = []
        self._frames_by_instance: dict[str, dict[str, Any]] = {}
        self.journal: list[dict[str, Any]] = []
        self.step_log: list[dict[str, Any]] = []
        self.trace_events: list[dict[str, Any]] = []
        self.failures: list[dict[str, Any]] = []
        self.rollbacks: list[dict[str, Any]] = []
        self.adjudications: list[dict[str, Any]] = []
        self.concurrent_results: list[dict[str, Any]] = []
        self.outcome: dict[str, Any] | None = None
        self._statement_seq = 0
        self._journal_seq = 0
        self._started = False
        self._finished = False
        self._sqlite_tx_active = False
        self.record: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        if self._started:
            raise RuntimeError("GateKernel can only run once per instance")
        self._started = True
        self.conn.execute("BEGIN")
        self._sqlite_tx_active = True
        self._process_concurrent("start")

        drift_marks = self._drift_mark_index()
        for step in self.plan["steps"]:
            if self.outcome is not None:
                self._append_skipped(step)
                continue
            entry = self._new_step_entry(step)
            mark = drift_marks.get(step["id"])
            if mark:
                entry["drift_mark"] = mark

            before_injection = self._take_injection(step["id"], "before")
            if before_injection is not None:
                entry["status"] = "FAILED"
                entry["failure_id"] = before_injection["id"]
                self._handle_injection(before_injection, step, entry)
                self._finish_entry(step, entry)
                self.step_log.append(entry)
                if self.outcome is None:
                    self._process_concurrent(step["id"])
                continue

            try:
                self._dispatch(step, entry)
                if entry.get("status") != "TERMINAL":
                    entry["status"] = "OK"
            except GateKernelError as exc:
                entry["status"] = "FAILED"
                entry["error"] = exc.to_dict()
                self._handle_dispatch_error(exc, step, entry)
            except sqlite3.Error as exc:  # pragma: no cover - defensive
                wrapped = GateKernelError(
                    "E_SQLITE", f"sqlite error: {exc}", step_id=step["id"], offset=step["offset"]
                )
                entry["status"] = "FAILED"
                entry["error"] = wrapped.to_dict()
                self._handle_dispatch_error(wrapped, step, entry)

            after_injection = self._take_injection(step["id"], "after")
            if after_injection is not None and self.outcome is None:
                entry["status"] = "FAILED_AFTER_EFFECT"
                error = InjectedFailure(
                    str(after_injection["error_code"]),
                    str(after_injection["message"]),
                    injection_id=str(after_injection["id"]),
                    step_id=step["id"],
                    offset=step["offset"],
                    target_savepoint=after_injection.get("target_savepoint"),
                    reason_code=after_injection.get("reason_code"),
                )
                entry["error"] = error.to_dict()
                self._handle_injection(after_injection, step, entry)

            self._finish_entry(step, entry)
            self.step_log.append(entry)
            if self.outcome is None:
                self._process_concurrent(step["id"])

        if self.outcome is None:
            self._finish_commit(step_id="<implicit>", reason="SCRIPT_COMPLETED")
        self._process_concurrent("end")
        self._finalize_record()
        self._finished = True
        return self.record  # type: ignore[return-value]

    def close(self) -> None:
        """Close the underlying SQLite connection (record is fully materialized)."""
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------
    # Trace entry helpers
    # ------------------------------------------------------------------

    def _new_step_entry(self, step: dict[str, Any]) -> dict[str, Any]:
        self._statement_seq += 1
        return {
            "sequence": self._statement_seq,
            "offset": step["offset"],
            "step_id": step["id"],
            "op": step.get("op"),
            "status": "PENDING",
            "source_savepoint": self._stack[-1]["name"] if self._stack else None,
            "lock_event_start": len(self.lock_mgr.events),
        }

    def _finish_entry(self, step: dict[str, Any], entry: dict[str, Any]) -> None:
        start = int(entry.pop("lock_event_start", 0))
        entry["lock_events"] = [dict(event) for event in self.lock_mgr.events[start:]]
        entry["source_savepoint_after"] = (
            self._stack[-1]["name"] if self._stack else None
        )

    def _append_skipped(self, step: dict[str, Any]) -> None:
        self._statement_seq += 1
        self.step_log.append(
            {
                "sequence": self._statement_seq,
                "offset": step["offset"],
                "step_id": step["id"],
                "op": step.get("op"),
                "status": "SKIPPED",
                "reason": self.outcome and self.outcome.get("reason_code"),
                "lock_events": [],
            }
        )

    def _drift_mark_index(self) -> dict[str, dict[str, Any]]:
        if not self.drift:
            return {}
        marks: dict[str, dict[str, Any]] = {}
        for marker in self.drift["trace_markers"]:
            for step_id in marker["step_ids"]:
                marks[step_id] = {
                    "marker_id": marker["marker_id"],
                    "code": marker["code"],
                    "base_interval": marker["base_interval"],
                    "modified_interval": marker["modified_interval"],
                }
        return marks

    def _take_injection(self, step_id: str, timing: str) -> dict[str, Any] | None:
        injection = self._injection_index.get((step_id, timing))
        if injection is None:
            return None
        injection_id = str(injection["id"])
        if injection_id in self._consumed_injections:
            return None
        self._consumed_injections.add(injection_id)
        return injection

    # ------------------------------------------------------------------
    # Failure handling and adjudication
    # ------------------------------------------------------------------

    def _handle_injection(
        self, injection: dict[str, Any], step: dict[str, Any], entry: dict[str, Any]
    ) -> None:
        target_name = injection.get("target_savepoint") or (
            self._stack[-1]["name"] if self._stack else None
        )
        entry["error"] = {
            "code": injection["error_code"],
            "message": injection["message"],
            "details": {
                "injection_id": injection["id"],
                "reason_code": injection.get("reason_code"),
                "target_savepoint": injection.get("target_savepoint"),
                "timing": injection.get("timing", "before"),
            },
        }
        failure_record = {
            "failure_id": injection["id"],
            "injection_id": injection["id"],
            "step_id": step["id"],
            "offset": step["offset"],
            "op": step.get("op"),
            "error_code": injection["error_code"],
            "reason_code": injection.get("reason_code"),
            "message": injection["message"],
            "timing": injection.get("timing", "before"),
            "target_savepoint": target_name,
            "stack_before": [frame["name"] for frame in self._stack],
        }
        self.failures.append(failure_record)
        self.trace_events.append({"event": "FAILURE_INJECTED", **failure_record})

        views_before = capture_views(self.conn)
        tables_before = dump_all_tables(self.conn)
        try:
            rollback = self.rollback_to(
                str(target_name),
                trigger="failure_injection",
                rollback_seq=len(self.rollbacks) + 1,
                step_id=step["id"],
                offset=step["offset"],
                cause=failure_record,
                views_before=views_before,
                tables_before=tables_before,
            )
        except SavepointError as exc:
            failure_record["recovery"] = "REJECTED_E_SAVEPOINT"
            failure_record["rollback_error"] = exc.to_dict()
            entry["recovered_to"] = None
            self.trace_events.append(
                {"event": "ROLLBACK_REJECTED", "error": exc.to_dict(), "step_id": step["id"]}
            )
            self._finish_full_rollback(
                reason_code="ROLLBACK_TARGET_REJECTED",
                business_code=exc.code,
                cause=exc.to_dict(),
                step_id=step["id"],
                offset=step["offset"],
            )
            return

        entry["recovered_to"] = target_name
        verdict = self._adjudicate(rollback)
        self.adjudications.append(verdict)
        rollback["adjudication"] = verdict
        if verdict["decision"] == "ROLLBACK_ALL":
            self._finish_full_rollback(
                reason_code=verdict["reason_code"],
                business_code="E_ADJUDICATION",
                evidence=verdict["evidence"],
                cause=failure_record,
                step_id=step["id"],
                offset=step["offset"],
            )

    def _handle_dispatch_error(
        self, exc: GateKernelError, step: dict[str, Any], entry: dict[str, Any]
    ) -> None:
        failure_record = {
            "failure_id": f"ERROR-{len(self.failures) + 1:03d}",
            "step_id": step["id"],
            "offset": step["offset"],
            "op": step.get("op"),
            "error_code": exc.code,
            "message": exc.message,
            "target_savepoint": self._stack[-1]["name"] if self._stack else None,
            "stack_before": [frame["name"] for frame in self._stack],
        }
        self.failures.append(failure_record)
        self.trace_events.append({"event": "STEP_ERROR", **failure_record})
        if exc.code == "E_SAVEPOINT":
            self._finish_full_rollback(
                reason_code="SAVEPOINT_REJECTED",
                business_code=exc.code,
                cause=exc.to_dict(),
                step_id=step["id"],
                offset=step["offset"],
            )
            return
        if self._stack:
            rollback = self.rollback_to(
                self._stack[-1]["name"],
                trigger="step_error",
                rollback_seq=len(self.rollbacks) + 1,
                step_id=step["id"],
                offset=step["offset"],
                cause=failure_record,
            )
            entry["recovered_to"] = rollback["target_savepoint"]
            verdict = self._adjudicate(rollback)
            self.adjudications.append(verdict)
            rollback["adjudication"] = verdict
            if verdict["decision"] == "ROLLBACK_ALL":
                self._finish_full_rollback(
                    reason_code=verdict["reason_code"],
                    business_code="E_ADJUDICATION",
                    evidence=verdict["evidence"],
                    cause=failure_record,
                    step_id=step["id"],
                    offset=step["offset"],
                )
        else:
            self._finish_full_rollback(
                reason_code="NO_SAVEPOINT_AVAILABLE",
                business_code=exc.code,
                cause=exc.to_dict(),
                step_id=step["id"],
                offset=step["offset"],
            )

    def _adjudicate(self, rollback: dict[str, Any]) -> dict[str, Any]:
        policy = self.case.adjudication_policy
        evidence: list[dict[str, Any]] = []
        decision = "CONTINUE_COMMIT"
        reason_code = "ALL_CHECKS_PASSED"

        outer_frames = [frame for frame in self._stack if frame["kind"] == "outer"]
        if policy["require_outer_savepoint"]:
            evidence.append(
                {
                    "check": "outer_savepoint_active",
                    "passed": bool(outer_frames),
                    "outer_savepoints": [frame["name"] for frame in outer_frames],
                }
            )
            if not outer_frames:
                decision = "ROLLBACK_ALL"
                reason_code = "OUTER_SAVEPOINT_MISSING"

        baseline_checks = rollback["undo"]["baseline_checks"]
        baseline_ok = all(item["match"] for item in baseline_checks)
        evidence.append(
            {
                "check": "savepoint_baseline_restore",
                "passed": baseline_ok,
                "checked_rows": len(baseline_checks),
                "mismatches": [item for item in baseline_checks if not item["match"]],
            }
        )
        if policy["require_baseline_restore"] and not baseline_ok:
            decision = "ROLLBACK_ALL"
            reason_code = "BASELINE_RESTORE_MISMATCH"

        unresolved = self.lock_mgr.unresolved_conflicts()
        evidence.append(
            {
                "check": "lock_conflict_free",
                "passed": not unresolved,
                "unresolved_requests": unresolved,
                "held_lock_ids": [lock["lock_id"] for lock in self.lock_mgr.held_our_records()],
            }
        )
        if policy["block_on_unresolved_lock_conflict"] and unresolved:
            decision = "ROLLBACK_ALL"
            reason_code = "UNRESOLVED_LOCK_CONFLICT"

        remaining = rollback["remaining_intervals"]
        evidence.append(
            {
                "check": "remaining_statement_interval",
                "pending_interval": remaining["pending_interval"],
                "active_ranges_after_rollback": remaining["active_ranges"],
                "unexecuted_statement_count": max(
                    0,
                    remaining["pending_interval"]["to_offset"]
                    - remaining["pending_interval"]["from_offset"]
                    + 1,
                ),
            }
        )

        verdict = {
            "decision": decision,
            "reason_code": reason_code,
            "rollback_seq": rollback["rollback_seq"],
            "target_savepoint": rollback["target_savepoint"],
            "policy": policy,
            "evidence": evidence,
            "conclusion": (
                "外层保存点仍在、基线还原一致且无未解除锁冲突，继续执行剩余语句并提交"
                if decision == "CONTINUE_COMMIT"
                else f"裁决整体回滚：{reason_code}"
            ),
        }
        self.trace_events.append({"event": "ADJUDICATION", **verdict})
        return verdict

    # ------------------------------------------------------------------
    # Savepoint operations
    # ------------------------------------------------------------------

    def _find_frame(self, name: str) -> dict[str, Any] | None:
        for frame in self._stack:
            if frame["name"] == name:
                return frame
        return None

    def _create_savepoint(self, step: dict[str, Any]) -> None:
        name = str(step["name"])
        if self._find_frame(name) is not None:
            raise SavepointError(
                f"savepoint {name!r} already active",
                reason="SAVEPOINT_DUPLICATE",
                step_id=step["id"],
                offset=step["offset"],
                details={"active_stack": [f["name"] for f in self._stack]},
            )
        plan_frame = next(
            (item for item in self.plan["savepoints"] if item["start_step_id"] == step["id"]),
            None,
        )
        instance = plan_frame["instance"] if plan_frame else f"sp-runtime-{len(self._frames_by_instance) + 1:03d}"
        frame = {
            "instance": instance,
            "name": name,
            "kind": step.get("kind") or ("outer" if step.get("team") in (None, "") else "team"),
            "team": step.get("team"),
            "parent_name": self._stack[-1]["name"] if self._stack else None,
            "start_offset": step["offset"],
            "start_step_id": step["id"],
            "baseline": self._capture_baseline(),
            "status": "ACTIVE",
        }
        self._stack.append(frame)
        self._frames_by_instance[instance] = frame
        self.trace_events.append(
            {
                "event": "SAVEPOINT_CREATE",
                "savepoint": name,
                "instance": instance,
                "kind": frame["kind"],
                "team": frame["team"],
                "parent": frame["parent_name"],
                "step_id": step["id"],
                "offset": step["offset"],
                "stack": [item["name"] for item in self._stack],
            }
        )

    def _release_savepoint(self, step: dict[str, Any]) -> None:
        name = str(step["name"])
        index = next((i for i, frame in enumerate(self._stack) if frame["name"] == name), None)
        if index is None:
            raise SavepointError(
                f"cannot release savepoint {name!r}: not active",
                reason="SAVEPOINT_NOT_FOUND",
                step_id=step["id"],
                offset=step["offset"],
                details={"active_stack": [f["name"] for f in self._stack]},
            )
        popped = self._stack[index:]
        for frame in popped:
            frame["status"] = "RELEASED"
        self._stack = self._stack[:index]
        self.trace_events.append(
            {
                "event": "SAVEPOINT_RELEASE",
                "savepoint": name,
                "step_id": step["id"],
                "offset": step["offset"],
                "released_frames": [frame["name"] for frame in popped],
                "stack_after": [frame["name"] for frame in self._stack],
                "note": "savepoint release does not release transaction-level locks",
            }
        )

    def rollback_to(
        self,
        name: str,
        *,
        trigger: str,
        rollback_seq: int,
        step_id: str,
        offset: int,
        cause: dict[str, Any] | None = None,
        views_before: dict[str, list[dict[str, Any]]] | None = None,
        tables_before: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Roll back all active effects after savepoint ``name``.

        Validates the target first: a missing target raises E_SAVEPOINT without
        mutating the stack, journal, locks or data.
        """
        target = self._find_frame(name)
        if target is None:
            raise SavepointError(
                f"cannot roll back to savepoint {name!r}: it is not in the active stack",
                reason="ROLLBACK_TARGET_NOT_FOUND",
                step_id=step_id,
                offset=offset,
                details={
                    "target_savepoint": name,
                    "active_stack": [frame["name"] for frame in self._stack],
                    "stack_unchanged": True,
                },
            )

        stack_before = [frame["name"] for frame in self._stack]
        owner_names = descendant_names(self.plan, name)

        scope = [
            record
            for record in self.journal
            if not record["reversed"]
            and record["offset"] > target["start_offset"]
            and name in record["chain"]
        ]
        scope.sort(key=lambda record: record["seq"])
        update_counts = Counter(
            (record["table"], record["pk_key"])
            for record in scope
            if record["op"] == "update"
        )
        double_modified_keys = {key for key, count in update_counts.items() if count >= 2}

        if views_before is None:
            views_before = capture_views(self.conn)
        if tables_before is None:
            tables_before = dump_all_tables(self.conn)

        reversed_statements: list[dict[str, Any]] = []
        for record in reversed(scope):
            reversal = self._reverse_journal_record(record, double_modified_keys)
            reversed_statements.append(reversal)
            record["reversed"] = True
            record["reversal"] = reversal

        double_modified_rows = self._build_double_modified_chains(scope, double_modified_keys)
        baseline_checks = self._verify_baseline(target, scope)

        lock_result = self.lock_mgr.release_for_savepoint(
            owner_names,
            rollback_seq=rollback_seq,
            target_savepoint=name,
            step_id=step_id,
            offset=offset,
        )

        views_after = capture_views(self.conn)
        view_diff = diff_views(views_before, views_after, focus_team=target.get("team"))
        tables_after = dump_all_tables(self.conn)

        removed_frames = self._stack[self._stack.index(target) + 1 :]
        for frame in removed_frames:
            frame["status"] = "ROLLED_BACK_DESCENDANT"
        self._stack = self._stack[: self._stack.index(target) + 1]

        remaining_intervals = self._remaining_intervals(offset)
        event = {
            "event": "ROLLBACK_TO_SAVEPOINT",
            "rollback_seq": rollback_seq,
            "trigger": trigger,
            "target_savepoint": name,
            "target_instance": target["instance"],
            "target_team": target.get("team"),
            "target_offset": target["start_offset"],
            "requested_at_step": step_id,
            "requested_at_offset": offset,
            "cause": cause,
            "stack_before": stack_before,
            "stack_after": [frame["name"] for frame in self._stack],
            "released_savepoint_subtree": sorted(owner_names),
            "scope": {
                "target_offset": target["start_offset"],
                "failure_offset": offset,
                "statement_offsets": [record["offset"] for record in scope],
                "step_ids": [record["step_id"] for record in scope],
                "record_seqs": [record["seq"] for record in scope],
                "already_undone_offsets": sorted(
                    {
                        record["offset"]
                        for record in self.journal
                        if record["reversed"] and record not in scope
                    }
                ),
            },
            "undo": {
                "reversed_statements": reversed_statements,
                "double_modified_rows": double_modified_rows,
                "baseline_checks": baseline_checks,
                "baseline_restore_ok": all(item["match"] for item in baseline_checks),
            },
            "data_snapshot_before": tables_before,
            "data_snapshot_after": tables_after,
            "locks": lock_result,
            "views": {
                "before": views_before,
                "after": views_after,
                "diff": view_diff,
                "compact_diff": view_diff_key_set(view_diff),
            },
            "remaining_intervals": remaining_intervals,
        }
        self.rollbacks.append(event)
        self.trace_events.append(
            {
                "event": "ROLLBACK_TO_SAVEPOINT",
                "rollback_seq": rollback_seq,
                "target_savepoint": name,
                "reversed_count": len(reversed_statements),
                "released_lock_ids": [item["lock_id"] for item in lock_result["released"]],
                "queue_granted": [item.get("request_id") for item in lock_result["queue_granted"]],
                "stack_after": event["stack_after"],
            }
        )
        return event

    def _reverse_journal_record(
        self, record: dict[str, Any], double_modified_keys: set[tuple[str, str]]
    ) -> dict[str, Any]:
        table = record["table"]
        pk_columns = record["pk_columns"]
        pk_values = record["pk_values"]
        is_double = (table, record["pk_key"]) in double_modified_keys
        if record["op"] == "insert":
            where = " AND ".join(f'"{col}" = ?' for col in pk_columns)
            self.conn.execute(f'DELETE FROM "{table}" WHERE {where}', list(pk_values))
            return {
                "seq": record["seq"],
                "offset": record["offset"],
                "step_id": record["step_id"],
                "op": "insert",
                "table": table,
                "pk_columns": pk_columns,
                "pk_values": pk_values,
                "action": "DELETE_INSERTED_ROW",
                "deleted_row": record["after_image"],
                "double_modified": False,
                "detail": "插入行在回滚区间内被撤销：物理删除",
            }

        before_image = record["before_image"]
        after_image = record["after_image"]
        set_columns = [col for col in before_image if col not in pk_columns]
        assignments = ", ".join(f'"{col}" = ?' for col in set_columns)
        where = " AND ".join(f'"{col}" = ?' for col in pk_columns)
        params = [before_image[col] for col in set_columns] + list(pk_values)
        self.conn.execute(f'UPDATE "{table}" SET {assignments} WHERE {where}', params)
        restored_fields = {
            col: {"from": after_image.get(col), "to": before_image.get(col)}
            for col in record.get("changed_fields", {})
        }
        return {
            "seq": record["seq"],
            "offset": record["offset"],
            "step_id": record["step_id"],
            "op": "update",
            "table": table,
            "pk_columns": pk_columns,
            "pk_values": pk_values,
            "action": "RESTORE_BEFORE_IMAGE",
            "version_from": after_image.get("row_version"),
            "version_to": before_image.get("row_version"),
            "last_sp_from": after_image.get("last_sp"),
            "last_sp_to": before_image.get("last_sp"),
            "restored_fields": restored_fields,
            "double_modified": is_double,
            "detail": (
                "该行在保存点后被二次修改：按逆序先还原本次前镜像，最终回到保存点初始版本"
                if is_double
                else "按语句逆序还原为该语句执行前镜像"
            ),
        }

    def _build_double_modified_chains(
        self, scope: list[dict[str, Any]], double_keys: set[tuple[str, str]]
    ) -> list[dict[str, Any]]:
        chains: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for record in scope:
            key = (record["table"], record["pk_key"])
            if key not in double_keys or record["op"] != "update":
                continue
            chains.setdefault(key, []).append(
                {
                    "offset": record["offset"],
                    "step_id": record["step_id"],
                    "version_before": record["version_before"],
                    "version_after": record["version_after"],
                    "last_sp_before": record["last_sp_before"],
                    "last_sp_after": record["last_sp_after"],
                }
            )
        result = []
        for (table, pk_key), chain in sorted(chains.items()):
            result.append(
                {
                    "table": table,
                    "pk_key": pk_key,
                    "mutation_chain_in_execution_order": chain,
                    "rollback_effect": "逆序还原后该行等于保存点初始镜像（含 row_version / last_sp）",
                }
            )
        return result

    def _verify_baseline(
        self, target: dict[str, Any], scope: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        touched: dict[tuple[str, str], dict[str, Any]] = {}
        for record in scope:
            touched[(record["table"], record["pk_key"])] = record
        for (table, pk_key), record in sorted(touched.items()):
            pk_columns = record["pk_columns"]
            where = " AND ".join(f'"{col}" = ?' for col in pk_columns)
            row = self.conn.execute(
                f'SELECT * FROM "{table}" WHERE {where}', list(record["pk_values"])
            ).fetchone()
            baseline_row = target["baseline"].get(table, {}).get(pk_key)
            if record["op"] == "insert":
                match = row is None and baseline_row is None
                checks.append(
                    {
                        "table": table,
                        "pk_key": pk_key,
                        "kind": "insert_removed",
                        "expected_present": False,
                        "actual_present": row is not None,
                        "match": match,
                    }
                )
                continue
            actual = dict(row) if row is not None else None
            match = actual == baseline_row
            checks.append(
                {
                    "table": table,
                    "pk_key": pk_key,
                    "kind": "update_restored",
                    "expected_version": (baseline_row or {}).get("row_version"),
                    "actual_version": (actual or {}).get("row_version"),
                    "expected_last_sp": (baseline_row or {}).get("last_sp"),
                    "actual_last_sp": (actual or {}).get("last_sp"),
                    "match": match,
                }
            )
        return checks

    def _remaining_intervals(self, failed_offset: int) -> dict[str, Any]:
        active_offsets: set[int] = set()
        undone_offsets: set[int] = set()
        for record in self.journal:
            if record["reversed"]:
                undone_offsets.add(record["offset"])
            else:
                active_offsets.add(record["offset"])
        for lock in self.lock_mgr.our_locks.values():
            if lock.disposition == "HELD":
                active_offsets.add(lock.acquired_offset)
        total = len(self.plan["steps"])
        return {
            "active_effect_offsets": sorted(active_offsets),
            "active_ranges": _merge_ranges(sorted(active_offsets)),
            "undone_offsets": sorted(undone_offsets),
            "undone_ranges": _merge_ranges(sorted(undone_offsets)),
            "pending_interval": {"from_offset": failed_offset + 1, "to_offset": total},
        }

    # ------------------------------------------------------------------
    # Step dispatch
    # ------------------------------------------------------------------

    def _dispatch(self, step: dict[str, Any], entry: dict[str, Any]) -> None:
        op = step["op"]
        if op == "savepoint":
            self._create_savepoint(step)
        elif op == "release":
            self._release_savepoint(step)
        elif op == "rollback_to":
            rollback = self.rollback_to(
                str(step["name"]),
                trigger="script_rollback_statement",
                rollback_seq=len(self.rollbacks) + 1,
                step_id=step["id"],
                offset=step["offset"],
            )
            verdict = self._adjudicate(rollback)
            self.adjudications.append(verdict)
            rollback["adjudication"] = verdict
            if verdict["decision"] == "ROLLBACK_ALL":
                self._finish_full_rollback(
                    reason_code=verdict["reason_code"],
                    business_code="E_ADJUDICATION",
                    evidence=verdict["evidence"],
                    step_id=step["id"],
                    offset=step["offset"],
                )
                entry["status"] = "TERMINAL"
        elif op == "insert":
            self._execute_insert(step)
        elif op == "update":
            self._execute_update(step)
        elif op == "cert_check":
            self._execute_cert_check(step)
        elif op == "acquire_lock":
            frame = self._stack[-1] if self._stack else None
            self.lock_mgr.acquire_our_lock(step, step["offset"], frame)
        elif op == "release_lock":
            record = self.lock_mgr.release_explicit(str(step["lock_id"]), step_id=step["id"])
            entry["released_lock"] = record
        elif op == "commit":
            self._finish_commit(step_id=step["id"], reason="EXPLICIT_COMMIT")
            entry["status"] = "TERMINAL"
        elif op == "rollback":
            self._finish_full_rollback(
                reason_code="EXPLICIT_ROLLBACK",
                business_code="E_ROLLBACK",
                step_id=step["id"],
                offset=step["offset"],
            )
            entry["status"] = "TERMINAL"
        else:
            raise GateKernelError(
                "E_SCRIPT", f"unsupported operation {op!r}", step_id=step["id"], offset=step["offset"]
            )

    def _table_columns(self, table: str) -> list[str]:
        return [row[1] for row in self.conn.execute(f'PRAGMA table_info("{table}")').fetchall()]

    def _current_sp_name(self) -> str | None:
        return self._stack[-1]["name"] if self._stack else None

    def _execute_insert(self, step: dict[str, Any]) -> None:
        table = str(step["table"])
        values = dict(step.get("values") or {})
        if not values:
            raise GateKernelError("E_SCRIPT", "insert requires non-empty values", step_id=step["id"])
        columns = self._table_columns(table)
        if "last_sp" in columns and "last_sp" not in values:
            values["last_sp"] = self._current_sp_name() or "<top-level>"
        if "row_version" in columns and "row_version" not in values:
            values["row_version"] = 1
        unknown = set(values) - set(columns)
        if unknown:
            raise GateKernelError(
                "E_SCRIPT",
                f"unknown columns for {table}: {sorted(unknown)}",
                step_id=step["id"],
                details={"table_columns": columns},
            )
        col_names = list(values)
        quoted_columns = ", ".join(f'"{col}"' for col in col_names)
        sql = (
            f'INSERT INTO "{table}" ({quoted_columns}) '
            f'VALUES ({", ".join("?" for _ in col_names)})'
        )
        self.conn.execute(sql, [values[col] for col in col_names])
        pk_columns = primary_key_columns(self.conn, table)
        pk_values = [values[col] for col in pk_columns]
        after_row = self._select_by_pk(table, pk_columns, pk_values)
        self._append_journal(
            step=step,
            op="insert",
            table=table,
            pk_columns=pk_columns,
            pk_values=pk_values,
            before_image=None,
            after_image=after_row,
            changed_fields={col: {"before": None, "after": after_row.get(col)} for col in col_names},
        )

    def _execute_update(self, step: dict[str, Any]) -> None:
        table = str(step["table"])
        assignments = dict(step.get("set") or {})
        increments = dict(step.get("increment") or {})
        if not assignments and not increments:
            raise GateKernelError("E_SCRIPT", "update requires set and/or increment", step_id=step["id"])
        columns = self._table_columns(table)
        if "last_sp" in columns and "last_sp" not in assignments and "last_sp" not in increments:
            assignments["last_sp"] = self._current_sp_name() or "<top-level>"
        where_sql, where_params = _where_clause(step.get("where"))
        if not where_sql and not step.get("allow_all", False):
            raise GateKernelError("E_SCRIPT", "update requires a where clause", step_id=step["id"])

        before_rows = self.conn.execute(
            f'SELECT * FROM "{table}"{where_sql}', where_params
        ).fetchall()
        before_images = [dict(row) for row in before_rows]

        set_parts: list[str] = []
        params: list[Any] = []
        for column, value in assignments.items():
            if column not in columns:
                raise GateKernelError("E_SCRIPT", f"unknown column {column!r} for {table}", step_id=step["id"])
            set_parts.append(f'"{column}" = ?')
            params.append(value)
        for column, delta in increments.items():
            if column not in columns:
                raise GateKernelError("E_SCRIPT", f"unknown increment column {column!r}", step_id=step["id"])
            set_parts.append(f'"{column}" = "{column}" + ?')
            params.append(delta)
        sql = f'UPDATE "{table}" SET {", ".join(set_parts)}{where_sql}'
        self.conn.execute(sql, [*params, *where_params])

        pk_columns = primary_key_columns(self.conn, table)
        after_rows = self.conn.execute(
            f'SELECT * FROM "{table}"{where_sql}', where_params
        ).fetchall()
        after_images = [dict(row) for row in after_rows]
        after_by_pk = {_pk_tuple(row, pk_columns): row for row in after_images}
        for before_image in before_images:
            pk_values = [before_image[col] for col in pk_columns]
            after_image = after_by_pk.get(_pk_tuple(before_image, pk_columns))
            if after_image is None:  # pragma: no cover - defensive
                after_image = self._select_by_pk(table, pk_columns, pk_values)
            changed = {
                col: {"before": before_image.get(col), "after": after_image.get(col)}
                for col in set(before_image) | set(after_image)
                if before_image.get(col) != after_image.get(col)
            }
            self._append_journal(
                step=step,
                op="update",
                table=table,
                pk_columns=pk_columns,
                pk_values=pk_values,
                before_image=before_image,
                after_image=after_image,
                changed_fields=changed,
            )

    def _execute_cert_check(self, step: dict[str, Any]) -> None:
        appointment_id = str(step.get("appointment_id"))
        appt = self.conn.execute(
            'SELECT * FROM appointment WHERE appointment_id = ?', [appointment_id]
        ).fetchone()
        if appt is None:
            raise GateKernelError(
                "E_VALIDATION", f"cert_check unknown appointment {appointment_id}", step_id=step["id"]
            )
        appt_row = dict(appt)
        truck = self.conn.execute(
            'SELECT * FROM truck WHERE truck_plate = ?', [appt_row["truck_plate"]]
        ).fetchone()
        shift_date = self.case.shift_date
        cert_doc_no = str(step.get("cert_doc_no") or (dict(truck)["cert_doc_no"] if truck else ""))
        expired = bool(truck is not None and dict(truck)["cert_expiry"] < shift_date)
        doc_mismatch = bool(truck is not None and dict(truck)["cert_doc_no"] != cert_doc_no)
        passed = not expired and not doc_mismatch
        result = "PASS" if passed else "FAIL"
        note = "证件校验通过" if passed else (
            f"证件过期（有效期 {dict(truck)['cert_expiry']} < {shift_date}）" if expired
            else "证件号与拖车档案不一致"
        )
        check_id = str(step.get("check_id") or f"GC-AUTO-{step['offset']}")
        self._execute_insert(
            {
                "id": step["id"],
                "offset": step["offset"],
                "op": "insert",
                "table": "gate_check",
                "values": {
                    "check_id": check_id,
                    "appointment_id": appointment_id,
                    "team_id": appt_row["team_id"],
                    "cert_doc_no": cert_doc_no,
                    "cert_result": result,
                    "check_note": note,
                    "row_version": 1,
                },
            }
        )
        self._execute_update(
            {
                "id": step["id"],
                "offset": step["offset"],
                "op": "update",
                "table": "appointment",
                "where": {"appointment_id": appointment_id},
                "set": {"cert_status": "VALID" if passed else "INVALID"},
                "increment": {"row_version": 1},
            }
        )
        if not passed:
            raise GateKernelError(
                "CERT_VALIDATION_FAILED", note, step_id=step["id"], offset=step["offset"],
                details={"appointment_id": appointment_id, "cert_result": "FAIL"},
            )

    def _append_journal(
        self,
        *,
        step: dict[str, Any],
        op: str,
        table: str,
        pk_columns: list[str],
        pk_values: list[Any],
        before_image: dict[str, Any] | None,
        after_image: dict[str, Any],
        changed_fields: dict[str, Any],
    ) -> dict[str, Any]:
        self._journal_seq += 1
        record = {
            "seq": self._journal_seq,
            "step_sequence": self._statement_seq,
            "offset": step["offset"],
            "step_id": step["id"],
            "op": op,
            "table": table,
            "pk_columns": pk_columns,
            "pk_values": pk_values,
            "pk_key": canonical_json(pk_values),
            "before_image": before_image,
            "after_image": after_image,
            "changed_fields": changed_fields,
            "version_before": (before_image or {}).get("row_version"),
            "version_after": after_image.get("row_version"),
            "last_sp_before": (before_image or {}).get("last_sp"),
            "last_sp_after": after_image.get("last_sp"),
            "sp": self._current_sp_name(),
            "chain": [frame["name"] for frame in self._stack],
            "reversed": False,
            "reversal": None,
        }
        self.journal.append(record)
        return record

    def _select_by_pk(
        self, table: str, pk_columns: list[str], pk_values: list[Any]
    ) -> dict[str, Any]:
        where = " AND ".join(f'"{col}" = ?' for col in pk_columns)
        row = self.conn.execute(
            f'SELECT * FROM "{table}" WHERE {where}', list(pk_values)
        ).fetchone()
        return dict(row) if row is not None else {}

    # ------------------------------------------------------------------
    # Concurrent external sessions
    # ------------------------------------------------------------------

    def _process_concurrent(self, after_step: str) -> None:
        for action in self.case.concurrent_actions:
            action_id = str(action.get("id"))
            if action_id in self._consumed_concurrent:
                continue
            if str(action.get("after_step", "")) != str(after_step):
                continue
            self._consumed_concurrent.add(action_id)
            if action.get("action") == "acquire":
                result = self.lock_mgr.external_request(action)
                self.concurrent_results.append(
                    {"action_id": action_id, "after_step": after_step, "result": result}
                )
            elif action.get("action") == "release":
                event = self.lock_mgr.external_release(action)
                self.concurrent_results.append(
                    {"action_id": action_id, "after_step": after_step, "result": event}
                )

    # ------------------------------------------------------------------
    # Terminal transitions
    # ------------------------------------------------------------------

    def _finish_commit(self, *, step_id: str, reason: str) -> None:
        if self.outcome is not None:
            return
        released_locks = self.lock_mgr.release_all(reason="COMMIT", step_id=step_id)
        if self._sqlite_tx_active:
            self.conn.execute("COMMIT")
            self._sqlite_tx_active = False
        self.outcome = {
            "decision": "COMMIT",
            "reason_code": reason,
            "business_code": "OK",
            "final_step_id": step_id,
            "released_locks_at_commit": [item["lock_id"] for item in released_locks],
            "conclusion": "剩余语句执行完成，事务提交；保留各成功班组与外层批次数据",
        }
        self.trace_events.append({"event": "COMMIT", **self.outcome})

    def _finish_full_rollback(
        self,
        *,
        reason_code: str,
        business_code: str,
        cause: dict[str, Any] | None = None,
        evidence: list[dict[str, Any]] | None = None,
        step_id: str | None = None,
        offset: int | None = None,
    ) -> None:
        if self.outcome is not None:
            return
        # Audit-grade compensation for every still-active journal record,
        # in reverse order. Already-rolled-back records stay untouched.
        compensated = []
        for record in reversed([item for item in self.journal if not item["reversed"]]):
            reversal = self._reverse_journal_record(record, set())
            reversal["phase"] = "full_rollback"
            record["reversed"] = True
            record["reversal"] = reversal
            compensated.append(reversal)
        released_locks = self.lock_mgr.release_all(
            reason="FULL_ROLLBACK", step_id=step_id, offset=offset
        )
        if self._sqlite_tx_active:
            self.conn.execute("ROLLBACK")
            self._sqlite_tx_active = False
        self.outcome = {
            "decision": "ROLLBACK_ALL",
            "reason_code": reason_code,
            "business_code": business_code,
            "final_step_id": step_id,
            "offset": offset,
            "cause": cause,
            "evidence": evidence or [],
            "compensated_statements": [
                {"seq": item["seq"], "step_id": item["step_id"], "offset": item["offset"],
                 "action": item["action"], "table": item["table"]}
                for item in compensated
            ],
            "released_all_lock_ids": [item["lock_id"] for item in released_locks],
            "conclusion": f"事务整体回滚：{reason_code}",
        }
        self.trace_events.append({"event": "FULL_ROLLBACK", **{
            "reason_code": reason_code, "business_code": business_code,
            "compensated_count": len(compensated),
            "released_lock_ids": [item["lock_id"] for item in released_locks],
        }})

    # ------------------------------------------------------------------
    # Record assembly
    # ------------------------------------------------------------------

    def _capture_baseline(self) -> dict[str, dict[str, dict[str, Any]]]:
        baseline: dict[str, dict[str, dict[str, Any]]] = {}
        for table in table_names(self.conn):
            rows = _dump_table(self.conn, table)
            pk = primary_key_columns(self.conn, table)
            baseline[table] = {
                canonical_json([row.get(col) for col in pk] if pk else row): row
                for row in rows
            }
        return baseline

    def _finalize_record(self) -> None:
        final_tables = dump_all_tables(self.conn)
        version_set = [
            {
                "table": table,
                "rows": rows,
            }
            for table, rows in sorted(final_tables.items())
        ]
        record = {
            "format": "gate-kernel/run-record-v1",
            "run_id": self.run_id,
            "case_id": self.case.case_id,
            "transaction_id": self.case.transaction_id,
            "title": getattr(self.case, "title", self.case.case_id),
            "script_id": self.case.script.get("script_id"),
            "source_paths": self.case.source_paths,
            "outcome": self.outcome,
            "savepoint_plan": self.plan,
            "script_drift": self.drift,
            "execution_trace": {
                "step_log": self.step_log,
                "events": self.trace_events,
                "failure_records": self.failures,
                "concurrent_results": self.concurrent_results,
                "drift_markers": (self.drift or {}).get("trace_markers", []),
            },
            "failures": self.failures,
            "rollbacks": self.rollbacks,
            "adjudications": self.adjudications,
            "locks": self.lock_mgr.snapshot(),
            "session_views": {
                "final": capture_views(self.conn),
                "rollback_diffs": [
                    {
                        "rollback_seq": rb["rollback_seq"],
                        "target_savepoint": rb["target_savepoint"],
                        "target_team": rb["target_team"],
                        "diff": rb["views"]["diff"],
                        "compact_diff": rb["views"]["compact_diff"],
                    }
                    for rb in self.rollbacks
                ],
            },
            "row_versions": {
                "final_tables": final_tables,
                "version_set": version_set,
                "mutation_journal": [
                    {
                        "seq": item["seq"],
                        "offset": item["offset"],
                        "step_id": item["step_id"],
                        "op": item["op"],
                        "table": item["table"],
                        "pk_key": item["pk_key"],
                        "version_before": item["version_before"],
                        "version_after": item["version_after"],
                        "last_sp_before": item["last_sp_before"],
                        "last_sp_after": item["last_sp_after"],
                        "sp": item["sp"],
                        "reversed": item["reversed"],
                    }
                    for item in self.journal
                ],
            },
        }
        record["fingerprint"] = canonical_fingerprint(record)
        self.record = record


def _dump_table(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    from .canonical import dump_table

    return dump_table(conn, table)


def _pk_tuple(row: dict[str, Any], pk_columns: list[str]) -> tuple[Any, ...]:
    return tuple(row.get(col) for col in pk_columns)


def _where_clause(where: dict[str, Any] | None) -> tuple[str, list[Any]]:
    if not where:
        return "", []
    clauses: list[str] = []
    params: list[Any] = []
    for column, value in where.items():
        if value is None:
            clauses.append(f'"{column}" IS NULL')
        else:
            clauses.append(f'"{column}" = ?')
            params.append(value)
    return " WHERE " + " AND ".join(clauses), params


def _merge_ranges(offsets: list[int]) -> list[dict[str, int]]:
    if not offsets:
        return []
    ranges: list[dict[str, int]] = []
    start = previous = offsets[0]
    for value in offsets[1:]:
        if value == previous + 1:
            previous = value
            continue
        ranges.append({"from_offset": start, "to_offset": previous})
        start = previous = value
    ranges.append({"from_offset": start, "to_offset": previous})
    return ranges


def canonical_fingerprint(record: dict[str, Any]) -> str:
    """Stable digest of the results that must be identical across repeats."""
    rollback_canonical = []
    for rb in record.get("rollbacks", []):
        rollback_canonical.append(
            {
                "rollback_seq": rb["rollback_seq"],
                "target_savepoint": rb["target_savepoint"],
                "scope_step_ids": rb["scope"]["step_ids"],
                "reversed": [
                    {
                        "offset": item["offset"],
                        "step_id": item["step_id"],
                        "action": item["action"],
                        "table": item["table"],
                        "pk_values": item["pk_values"],
                        "version_from": item.get("version_from"),
                        "version_to": item.get("version_to"),
                        "last_sp_from": item.get("last_sp_from"),
                        "last_sp_to": item.get("last_sp_to"),
                    }
                    for item in rb["undo"]["reversed_statements"]
                ],
                "baseline_ok": rb["undo"]["baseline_restore_ok"],
                "released_lock_ids": sorted(item["lock_id"] for item in rb["locks"]["released"]),
                "retained_lock_ids": sorted(item["lock_id"] for item in rb["locks"]["retained"]),
                "compact_view_diff": rb["views"]["compact_diff"],
                "adjudication": {
                    "decision": rb["adjudication"]["decision"],
                    "reason_code": rb["adjudication"]["reason_code"],
                }
                if rb.get("adjudication")
                else None,
            }
        )
    payload = {
        "outcome": {
            "decision": record["outcome"]["decision"],
            "reason_code": record["outcome"]["reason_code"],
        },
        "final_tables": record["row_versions"]["final_tables"],
        "rollbacks": rollback_canonical,
        "adjudications": [
            {"decision": item["decision"], "reason_code": item["reason_code"]}
            for item in record.get("adjudications", [])
        ],
        "step_status": [
            {"offset": item["offset"], "step_id": item["step_id"], "status": item["status"]}
            for item in record["execution_trace"]["step_log"]
        ],
        "lock_disposition": [
            {"lock_id": item["lock_id"], "disposition": item["disposition"],
             "owner_savepoint": item["owner_savepoint"], "resource_key": item["resource_key"]}
            for item in record["locks"]["our_locks"]
        ],
    }
    return fingerprint(payload)
