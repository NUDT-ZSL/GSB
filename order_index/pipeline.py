from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .builder import OnlineIndexBuilder
from .config import Configuration, definition_to_dict, load_configuration
from .db import connect
from .gate import FairWriteGate, Ticket
from .index_store import IndexStore
from .query import QueryRunner
from .sample import load_event_stream, prepare_workspace, runtime_paths
from .verifier import OnlineIndexVerifier
from .writer import EventWriter, WriteResult


class OnlineIndexPipeline:
    def __init__(
        self,
        workdir: str | Path,
        definitions_path: str | Path,
        *,
        crash_after_scan_chunks: int | None = None,
        crash_after_replay_batches: int | None = None,
    ) -> None:
        self.workdir = Path(workdir)
        self.definitions_path = Path(definitions_path)
        self.configuration: Configuration = load_configuration(self.definitions_path)
        self.paths = runtime_paths(self.workdir)
        self.gate = FairWriteGate()
        self.builder = OnlineIndexBuilder(
            self.paths["db"],
            self.configuration,
            crash_after_scan_chunks=crash_after_scan_chunks,
            crash_after_replay_batches=crash_after_replay_batches,
        )
        self.writer = EventWriter(str(self.paths["db"]), self.configuration)
        self.query = QueryRunner(str(self.paths["db"]), self.configuration)
        self.verifier = OnlineIndexVerifier(str(self.paths["db"]), self.configuration)
        self.event_stream: dict[str, Any] = {}

    def prepare(self) -> dict[str, Any]:
        self.event_stream = prepare_workspace(self.workdir, self.configuration)
        return self.event_stream

    def ensure_prepared(self) -> dict[str, Any]:
        if not self.paths["db"].exists():
            return self.prepare()
        self.event_stream = load_event_stream(self.workdir)
        return self.event_stream

    def _db_connection(self, *, readonly: bool = False) -> sqlite3.Connection:
        return connect(self.paths["db"], readonly=readonly)

    def _report_fragment(self) -> dict[str, Any]:
        connection = self._db_connection(readonly=True)
        try:
            row = connection.execute(
                "SELECT report_json FROM _build_state WHERE singleton = 1"
            ).fetchone()
            return json.loads(row["report_json"]) if row is not None else {}
        finally:
            connection.close()

    def _save_fragment(self, key: str, value: Any) -> None:
        connection = self._db_connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT report_json FROM _build_state WHERE singleton = 1"
            ).fetchone()
            report = json.loads(row["report_json"]) if row is not None else {}
            report[key] = value
            connection.execute(
                "UPDATE _build_state SET report_json = ? WHERE singleton = 1",
                (json.dumps(report, ensure_ascii=False, sort_keys=True),),
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _load_report(self) -> dict[str, Any]:
        connection = self._db_connection(readonly=True)
        try:
            row = connection.execute(
                "SELECT report_json FROM _build_state WHERE singleton = 1"
            ).fetchone()
            return json.loads(row["report_json"]) if row is not None else {}
        finally:
            connection.close()

    def _event_outcomes(self) -> dict[int, dict[str, Any]]:
        connection = self._db_connection(readonly=True)
        try:
            rows = connection.execute(
                "SELECT * FROM _event_outcomes ORDER BY event_id"
            ).fetchall()
            return {
                int(row["event_id"]): {
                    "event_id": int(row["event_id"]),
                    "phase": row["phase"],
                    "status": row["status"],
                    "txn_seq": int(row["txn_seq"]),
                    "detail": json.loads(row["detail_json"]),
                }
                for row in rows
            }
        finally:
            connection.close()

    def _events_for_phase(self, phase: str) -> list[dict[str, Any]]:
        return [
            event
            for event in self.event_stream["events"]
            if event["phase"] == phase
        ]

    def apply_phase_events(self, phase: str, progress: int | None = None) -> list[dict[str, Any]]:
        existing = self._event_outcomes()
        results: list[dict[str, Any]] = []
        for event in self._events_for_phase(phase):
            event_id = int(event["event_id"])
            if event_id in existing:
                continue
            if progress is not None and int(event.get("at_chunk", 0)) > progress:
                continue
            write_result = self.writer.execute(event, phase, self.gate)
            results.append(self._write_result_summary(write_result))
        return results

    @staticmethod
    def _write_result_summary(result: WriteResult) -> dict[str, Any]:
        summary = {
            "event_id": result.event_id,
            "phase": result.phase,
            "status": result.status,
            "txn_seq": result.txn_seq,
            "label": result.detail.get("label"),
        }
        if result.status == "rejected":
            summary.update(
                {
                    "reason": result.detail.get("reason"),
                    "index_id": result.detail.get("index_id"),
                    "key": result.detail.get("key"),
                    "winner_row_id": result.detail.get("winner_row_id"),
                    "rejected_row_id": result.detail.get("rejected_row_id"),
                }
            )
        else:
            summary["index_actions"] = result.detail.get("index_actions", [])
        return summary

    def _scan_callback(self, phase: str, progress: int) -> None:
        if phase == "scan":
            self.apply_phase_events("scan", progress)
        elif phase == "replay":
            self.apply_phase_events("replay")

    def _save_scan_summary(self) -> dict[str, Any]:
        summary = self.builder.scan_summary()
        self._save_fragment("snapshot_scan", summary)
        return summary

    def _save_change_capture(self) -> dict[str, Any]:
        capture = self.builder.captured_classification()
        connection = self._db_connection(readonly=True)
        try:
            capture["admission_rejections"] = [
                {
                    "event_id": int(row["event_id"]),
                    "txn_seq": int(row["txn_seq"]),
                    "index_id": row["index_id"],
                    "key": json.loads(row["key_json"]),
                    "winner_row_id": int(row["winner_row_id"]),
                    "rejected_row_id": int(row["rejected_row_id"]),
                    "reason": row["reason"],
                }
                for row in connection.execute(
                    "SELECT * FROM _write_rejections ORDER BY rejection_id"
                ).fetchall()
            ]
        finally:
            connection.close()
        capture["event_outcomes"] = {
            str(event_id): outcome
            for event_id, outcome in self._event_outcomes().items()
        }
        self._save_fragment("change_capture", capture)
        return capture

    def _save_replay_summary(self) -> dict[str, Any]:
        replay_result = self.builder.replay_result()
        connection = self._db_connection(readonly=True)
        try:
            state_rows = connection.execute(
                "SELECT * FROM _index_state ORDER BY index_id"
            ).fetchall()
            index_counts = {}
            for definition in self.configuration.indexes:
                state = next(
                    row for row in state_rows if row["index_id"] == definition.id
                )
                after = IndexStore(str(self.paths["db"]), definition).count(connection)
                before = int(state["scan_initial_entries"])
                index_counts[definition.id] = {
                    "before_entries": before,
                    "after_entries": after,
                    "delta": after - before,
                    "replay_last_change_id": int(state["replay_last_change_id"]),
                }
            summary = {
                "before_entries": sum(
                    item["before_entries"] for item in index_counts.values()
                ),
                "after_entries": sum(
                    item["after_entries"] for item in index_counts.values()
                ),
                "entry_delta": sum(item["delta"] for item in index_counts.values()),
                "batches": replay_result.batches,
                "consumed_changes": replay_result.consumed_changes,
                "applied_mutations": replay_result.applied_mutations,
                "indexes": index_counts,
                "merged_or_skipped": [
                    row
                    for row in replay_result.audit_rows
                    if row["action"] in {"merged", "skipped_redundant"}
                ],
                "unique_rejections": [
                    row
                    for row in replay_result.audit_rows
                    if row["action"] == "rejected_unique"
                ],
                "admission_rejections": [
                    {
                        "event_id": int(row["event_id"]),
                        "txn_seq": int(row["txn_seq"]),
                        "index_id": row["index_id"],
                        "key": json.loads(row["key_json"]),
                        "winner_row_id": int(row["winner_row_id"]),
                        "rejected_row_id": int(row["rejected_row_id"]),
                        "reason": row["reason"],
                    }
                    for row in connection.execute(
                        "SELECT * FROM _write_rejections ORDER BY rejection_id"
                    ).fetchall()
                ],
            }
        finally:
            connection.close()
        self._save_fragment("replay", summary)
        return summary

    def _perform_switch(self) -> dict[str, Any]:
        switch_events = self._events_for_phase("switch")
        existing = self._event_outcomes()
        pending = [
            event
            for event in switch_events
            if int(event["event_id"]) not in existing
        ]
        if not pending:
            state = self.builder._state()
            connection = self._db_connection(readonly=True)
            try:
                switch_change_id = int(
                    connection.execute(
                        "SELECT COALESCE(MAX(last_switch_change_id), 0) FROM _index_state"
                    ).fetchone()[0]
                )
            finally:
                connection.close()
            available = {
                "available_txn_seq": int(state["published_txn_seq"]),
                "switch_change_id": switch_change_id,
                "logical_tick": int(state["published_txn_seq"]),
            }
            pre_queries = self.query.run_stage("switch_pre")
            post_queries = self.query.run_stage("switch_post")
            switch = {
                **available,
                "blocked_events": [],
                "resumed_results": [],
                "switch_pre_queries": pre_queries,
                "switch_post_queries": post_queries,
            }
            self._save_fragment("switch", switch)
            return switch

        main_ticket = self.gate.acquire_new("switch-critical-section")
        tickets: list[Ticket] = []
        results: list[WriteResult] = []
        errors: list[BaseException] = []
        lock = threading.Lock()
        threads: list[threading.Thread] = []

        def run_switch_writer(event: dict[str, Any], ticket: Ticket) -> None:
            try:
                result = self.writer.execute(
                    event, "switch", self.gate, ticket=ticket
                )
                with lock:
                    results.append(result)
            except BaseException as exc:
                with lock:
                    errors.append(exc)

        try:
            for event in pending:
                ticket = self.gate.register(
                    f"switch-event:{event['event_id']}", int(event["event_id"])
                )
                tickets.append(ticket)
            threads = [
                threading.Thread(
                    target=run_switch_writer,
                    args=(event, ticket),
                    name=f"switch-writer-{event['event_id']}",
                    daemon=False,
                )
                for event, ticket in zip(pending, tickets)
            ]
            for thread in threads:
                thread.start()
            self.gate.wait_until_blocked(tickets, timeout=10.0)
            blocked_events = [
                {
                    "attempt_order": position + 1,
                    "event_id": ticket.event_id,
                    "label": ticket.label,
                    "blocked_during_switch": True,
                }
                for position, ticket in enumerate(tickets)
            ]
            pre_queries = self.query.run_stage("switch_pre")
            self.builder.replay()
            available = self.builder.publish()
            post_queries = self.query.run_stage("switch_post")
        finally:
            self.gate.release(main_ticket)
            for thread in threads:
                thread.join(timeout=30.0)
            if any(thread.is_alive() for thread in threads):
                raise RuntimeError("switch writer did not resume after gate release")

        if errors:
            raise RuntimeError(f"switch writer failed: {errors[0]!r}") from errors[0]
        by_event = {result.event_id: result for result in results}
        resumed_results = [
            self._write_result_summary(by_event[int(event["event_id"])])
            for event in pending
        ]
        switch = {
            **available,
            "blocked_events": blocked_events,
            "resumed_results": resumed_results,
            "switch_pre_queries": pre_queries,
            "switch_post_queries": post_queries,
        }
        self._save_fragment("switch", switch)
        return switch

    def _event_outcome_summary(self) -> list[dict[str, Any]]:
        outcomes = self._event_outcomes()
        event_lookup = {
            int(event["event_id"]): event for event in self.event_stream["events"]
        }
        summary = []
        for event_id, outcome in sorted(outcomes.items()):
            event = event_lookup.get(event_id, {})
            item = {
                "event_id": event_id,
                "phase": outcome["phase"],
                "status": outcome["status"],
                "txn_seq": outcome["txn_seq"],
                "label": event.get("label"),
            }
            detail = outcome["detail"]
            if outcome["status"] == "rejected":
                item["reason"] = detail.get("reason")
                item["winner_row_id"] = detail.get("winner_row_id")
                item["rejected_row_id"] = detail.get("rejected_row_id")
                item["index_id"] = detail.get("index_id")
            else:
                item["maintenance"] = detail.get("maintenance")
                item["index_actions"] = detail.get("index_actions", [])
            summary.append(item)
        return summary

    def _replay_order_check(self) -> dict[str, Any]:
        connection = self._db_connection(readonly=True)
        try:
            state_rows = connection.execute(
                "SELECT * FROM _index_state ORDER BY index_id"
            ).fetchall()
            switch_change = max(
                int(row["last_switch_change_id"]) for row in state_rows
            ) if state_rows else 0
            cursor_rows = [
                {
                    "index_id": row["index_id"],
                    "replay_last_change_id": int(row["replay_last_change_id"]),
                }
                for row in state_rows
            ]
            logs = connection.execute(
                """
                SELECT change_id, txn_id FROM _cdc_log
                WHERE change_id > (
                    SELECT snapshot_change_id FROM _build_state WHERE singleton = 1
                )
                ORDER BY txn_id, change_id
                """
            ).fetchall()
            sequence = [
                {"change_id": int(row["change_id"]), "txn_seq": int(row["txn_id"])}
                for row in logs
            ]
            monotone = all(
                (left["txn_seq"], left["change_id"]) <= (right["txn_seq"], right["change_id"])
                for left, right in zip(sequence, sequence[1:])
            )
            cursor_complete = all(
                item["replay_last_change_id"] >= switch_change
                for item in cursor_rows
            )
            return {
                "source_commit_order_monotone": monotone,
                "consumption_cursor_complete": cursor_complete,
                "switch_change_id": switch_change,
                "cursors": cursor_rows,
                "source_change_count": len(sequence),
                "last_source_change": sequence[-1] if sequence else None,
            }
        finally:
            connection.close()

    def _final_checks(
        self,
        after_repair: dict[str, Any],
        replay_order: dict[str, Any],
        switch: dict[str, Any],
    ) -> dict[str, Any]:
        connection = self._db_connection(readonly=True)
        try:
            rejections = [
                {
                    "event_id": int(row["event_id"]),
                    "txn_seq": int(row["txn_seq"]),
                    "index_id": row["index_id"],
                    "key": json.loads(row["key_json"]),
                    "winner_row_id": int(row["winner_row_id"]),
                    "rejected_row_id": int(row["rejected_row_id"]),
                    "reason": row["reason"],
                }
                for row in connection.execute(
                    "SELECT * FROM _write_rejections ORDER BY rejection_id"
                ).fetchall()
            ]
        finally:
            connection.close()
        unique_ok = all(
            not index_report["actual_unique_violations"]
            and not index_report["base_unique_violations"]
            for index_report in after_repair["indexes"].values()
        )
        switch_not_half = all(
            query["path"] == "online_index" and query["hit_index"]
            for query in switch.get("switch_post_queries", [])
        ) and all(
            query["path"] == "base_table" and not query["hit_index"]
            for query in switch.get("switch_pre_queries", [])
        )
        return {
            "baseline_match": after_repair["missing_total"] == 0
            and after_repair["stale_total"] == 0,
            "no_missing_entries": after_repair["missing_total"] == 0,
            "no_stale_entries": after_repair["stale_total"] == 0,
            "unique_constraints_ok": unique_ok,
            "replay_commit_order_ok": replay_order["source_commit_order_monotone"]
            and replay_order["consumption_cursor_complete"],
            "switch_not_half_visible": switch_not_half,
            "concurrent_unique_rejections": rejections,
            "all_checks_passed": (
                after_repair["consistent"]
                and unique_ok
                and replay_order["source_commit_order_monotone"]
                and replay_order["consumption_cursor_complete"]
                and switch_not_half
            ),
        }

    def run(self) -> dict[str, Any]:
        event_stream = self.ensure_prepared()
        started_stage = self.builder.stage()
        if started_stage == "COMPLETE":
            report_path = self.paths["report"]
            if report_path.exists():
                return json.loads(report_path.read_text(encoding="utf-8"))
        resumed = started_stage not in {"NEW", "SEEDED"}
        existing_recovery = self._report_fragment().get("recovery")
        if not existing_recovery or resumed:
            self._save_fragment(
                "recovery",
                {
                    "resumed": resumed,
                    "started_stage": started_stage,
                    "first_start_stage": (existing_recovery or {}).get(
                        "first_start_stage", started_stage
                    ),
                    "checkpoint_model": "SQLite transaction plus per-index scan/replay cursors",
                },
            )

        if started_stage in {"NEW", "SEEDED"}:
            before_queries = self.query.run_stage("before")
            self._save_fragment("before_queries", before_queries)

        if self.builder.stage() in {"NEW", "SEEDED", "SCANNING"}:
            scan_summary = self.builder.scan(self._scan_callback)
            self._save_scan_summary()
        else:
            scan_summary = self.builder.scan_summary()
            if "snapshot_scan" not in self._report_fragment():
                self._save_scan_summary()

        if "during_queries" not in self._report_fragment():
            during_queries = self.query.run_stage("during")
            self._save_fragment("during_queries", during_queries)

        if self.builder.stage() in {"REPLAYING"}:
            self.apply_phase_events("replay")
            if "change_capture" not in self._report_fragment():
                self._save_change_capture()
            self.builder.replay()
            self._save_replay_summary()
        else:
            if "change_capture" not in self._report_fragment():
                self._save_change_capture()
            if "replay" not in self._report_fragment():
                self._save_replay_summary()

        current_stage = self.builder.stage()
        if current_stage in {"REPLAYING", "READY"}:
            switch = self._perform_switch()
        else:
            switch = self._report_fragment().get("switch", {})
        self._save_fragment("switch", switch)

        self.apply_phase_events("post")
        self._save_fragment("post_event_outcomes", self._event_outcome_summary())
        if "after_queries" not in self._report_fragment():
            after_queries = self.query.run_stage("after")
            self._save_fragment("after_queries", after_queries)

        baseline_counts = self.verifier.build_baseline()
        before_repair = self.verifier.verify()
        affected = {
            index_id: report["affected_partitions"]
            for index_id, report in before_repair["indexes"].items()
        }
        repair = self.verifier.repair(affected, self.gate)
        after_repair = self.verifier.verify()
        final_after_queries = self.query.run_stage("final_after")
        replay_order = self._replay_order_check()
        final_checks = self._final_checks(after_repair, replay_order, switch)

        connection = self._db_connection()
        try:
            connection.execute(
                "UPDATE _build_state SET stage = 'COMPLETE' WHERE singleton = 1"
            )
        finally:
            connection.close()

        fragment = self._report_fragment()
        report = {
            "schema_version": 1,
            "seed": self.configuration.seed,
            "index_definitions": [
                definition_to_dict(definition)
                for definition in self.configuration.indexes
            ],
            "recovery": fragment.get("recovery"),
            "snapshot_scan": scan_summary,
            "before_queries": fragment.get("before_queries", []),
            "during_queries": fragment.get("during_queries", []),
            "after_queries": fragment.get("after_queries", []),
            "change_capture": fragment.get("change_capture", {}),
            "replay": fragment.get("replay", {}),
            "switch": switch,
            "post_event_outcomes": fragment.get("post_event_outcomes", []),
            "verification": {
                "baseline_entries": baseline_counts,
                "before_repair": before_repair,
                "repair": repair,
                "after_repair": after_repair,
                "final_after_queries": final_after_queries,
            },
            "replay_order_check": replay_order,
            "final_checks": final_checks,
        }
        report_json = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        self.paths["report"].write_text(report_json + "\n", encoding="utf-8")
        self.paths["human_report"].write_text(
            self.render_human_report(report) + "\n", encoding="utf-8"
        )
        return report

    def render_human_report(self, report: dict[str, Any]) -> str:
        scan = report["snapshot_scan"]
        replay = report["replay"]
        switch = report["switch"]
        verification = report["verification"]
        lines = [
            "在线索引构建与一致性报告",
            f"seed={report['seed']} resumed={report['recovery']['resumed']} "
            f"started_stage={report['recovery']['started_stage']}",
            f"快照事务={scan['snapshot_txn_seq']} 扫描结束事务={scan['scan_end_txn_seq']}",
            f"扫描初始条目={scan['initial_entries_total']} "
            f"扫描期变更日志={scan['captured_changes_during_scan']}",
        ]
        for index_id, stats in scan["indexes"].items():
            lines.append(
                f"  {index_id}: rows={stats['rows_scanned']} "
                f"range=1..{stats['scan_end_row_id']} entries={stats['initial_entries']} "
                f"captured={stats['captured_table_changes']}"
            )
        lines.extend(
            [
                f"回放: before={replay['before_entries']} after={replay['after_entries']} "
                f"delta={replay['entry_delta']} consumed={replay['consumed_changes']} "
                f"applied={replay['applied_mutations']}",
                f"切换可用事务={switch['available_txn_seq']} "
                f"切换变更位点={switch['switch_change_id']} "
                f"阻塞写入={len(switch['blocked_events'])}",
            ]
        )
        for result in switch["resumed_results"]:
            lines.append(
                f"  恢复写入 event={result['event_id']} status={result['status']} "
                f"txn={result['txn_seq']}"
            )
        for stage in ("before_queries", "during_queries", "after_queries"):
            queries = report[stage]
            lines.append(f"{stage}:")
            for query in queries:
                lines.append(
                    f"  {query['query_id']} path={query['path']} "
                    f"hit={query['hit_index']} rows={query['rows_scanned']} "
                    f"plan={' | '.join(query['plan'])}"
                )
        lines.extend(
            [
                f"修复前: consistent={verification['before_repair']['consistent']} "
                f"missing={verification['before_repair']['missing_total']} "
                f"stale={verification['before_repair']['stale_total']}",
                f"局部重建: partitions={verification['repair']['rebuilt_partitions']} "
                f"entries={verification['repair']['rebuilt_entries']}",
                f"修复后: consistent={verification['after_repair']['consistent']} "
                f"missing={verification['after_repair']['missing_total']} "
                f"stale={verification['after_repair']['stale_total']}",
            ]
        )
        checks = report["final_checks"]
        lines.append(
            "最终核对: baseline_match={} unique_ok={} replay_order_ok={} "
            "switch_not_half_visible={} all_checks_passed={}".format(
                checks["baseline_match"],
                checks["unique_constraints_ok"],
                checks["replay_commit_order_ok"],
                checks["switch_not_half_visible"],
                checks["all_checks_passed"],
            )
        )
        return "\n".join(lines)
