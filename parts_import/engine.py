"""主处理程序：事务内事件登记、延迟校验、裁决执行、快照/版本/日记落盘。"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Any

from .adjudicate import build_disposition_snapshot, adjudicate
from .canonical import row_hash, write_json, write_jsonl
from .diary import Diary, render_diary_markdown
from .graph import build_schema_graph_report, render_dependency_order_markdown
from .report import build_family_report, render_family_report_markdown
from .schema_loader import deferred_foreign_keys, immediate_constraints_for_table, physical_ddl, table_map
from .snapshot_store import (
    capture_snapshot,
    snapshots_equal,
    write_version_index,
    write_version_snapshot,
)
from .validate import has_hard_conflicts, validate_deferred


class ImmediateViolation(Exception):
    def __init__(self, checked: list[dict[str, Any]], violations: list[dict[str, Any]]):
        self.checked = checked
        self.violations = violations
        super().__init__(f"立即约束违规: {violations}")


class ImportPipeline:
    def __init__(self, run_dir: str | Path, schema: dict[str, Any], seed: int, scenario: str):
        self.run_dir = Path(run_dir)
        self.schema = schema
        self.seed = seed
        self.scenario = scenario
        self.diary = Diary()
        self.row_versions: list[dict[str, Any]] = []
        self.rv_seq = 0
        self.batch_seq = 0
        self.origins: dict[tuple[str, Any], dict[str, Any]] = {}
        self.version_index: dict[str, Any] = {"versions": [], "current_version": 0}
        self.conn: sqlite3.Connection | None = None

    def prepare(self, event_files: dict[str, list[dict[str, Any]]]) -> None:
        if self.run_dir.exists():
            shutil.rmtree(self.run_dir)
        (self.run_dir / "batches").mkdir(parents=True)
        self.conn = sqlite3.connect(self.run_dir / "catalog.db", isolation_level=None)
        self.conn.execute("PRAGMA foreign_keys=OFF")
        for table in self.schema["tables"]:
            self.conn.execute(physical_ddl(table))

        graph_report = build_schema_graph_report(self.schema)
        write_json(self.run_dir / "schema_graph.json", graph_report)
        (self.run_dir / "dependency_order.md").write_text(
            render_dependency_order_markdown(graph_report), encoding="utf-8"
        )
        for filename, events in event_files.items():
            write_jsonl(self.run_dir / filename, events)
        write_json(
            self.run_dir / "events_meta.json",
            {
                "seed": self.seed,
                "scenario": self.scenario,
                "generator": "parts_import.events.build_event_bundle",
                "event_files": sorted(event_files.keys()),
                "note": "种子驱动常规名册；循环链/孤儿/唯一重复为固定构造冲突块，保证可复现。",
            },
        )

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _pending_checks(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        table_name = event["table"]
        data = event["data"]
        table_def = table_map(self.schema)[table_name]
        checks: list[dict[str, Any]] = []

        if event["event_type"] == "delete_fitment":
            deleted_pk = data.get(table_def["primary_key"][0])
            for fk in deferred_foreign_keys(self.schema):
                if fk["references"]["table"] != table_name:
                    continue
                source_col = fk["columns"][0]
                checks.append(
                    {
                        "constraint": fk["name"],
                        "timing": "DEFERRED",
                        "kind": "inbound_fk",
                        "field_path": (
                            f"{fk['source_table']}.{source_col} -> "
                            f"{table_name}.{fk['references']['columns'][0]}"
                        ),
                        "keys": [{"column": f"{fk['source_table']}.{source_col}", "value": deleted_pk}],
                    }
                )
            return checks

        for fk in table_def.get("foreign_keys", []):
            if fk.get("timing") != "DEFERRED":
                continue
            col = fk["columns"][0]
            value = data.get(col)
            if value is None:
                continue
            checks.append(
                {
                    "constraint": fk["name"],
                    "timing": "DEFERRED",
                    "kind": "fk",
                    "field_path": (
                        f"{table_name}.{col} -> {fk['references']['table']}."
                        f"{fk['references']['columns'][0]}"
                    ),
                    "keys": [
                        {
                            "column": col,
                            "value": value,
                            "target_table": fk["references"]["table"],
                            "target_column": fk["references"]["columns"][0],
                        }
                    ],
                }
            )
        for uc in table_def.get("unique_constraints", []):
            if uc.get("timing") != "DEFERRED":
                continue
            values = [data.get(col) for col in uc["columns"]]
            if any(value is None for value in values):
                continue
            checks.append(
                {
                    "constraint": uc["name"],
                    "timing": "DEFERRED",
                    "kind": "unique",
                    "field_path": f"{table_name}.({'+'.join(uc['columns'])})",
                    "keys": [
                        {"column": col, "value": value}
                        for col, value in zip(uc["columns"], values)
                    ],
                }
            )
        return checks

    def _apply_event(
        self, event: dict[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        assert self.conn is not None
        table_name = event["table"]
        table_def = table_map(self.schema)[table_name]
        pk_col = table_def["primary_key"][0]
        data = event["data"]
        actions: list[dict[str, Any]] = []
        select_cols = ", ".join(f'"{col["name"]}"' for col in table_def["columns"])
        column_names = [col["name"] for col in table_def["columns"]]

        if event["event_type"] == "delete_fitment":
            record_id = data[pk_col]
            before = self.conn.execute(
                f'SELECT {select_cols} FROM "{table_name}" WHERE "{pk_col}"=?',
                (record_id,),
            ).fetchone()
            deleted_row = dict(zip(column_names, before)) if before else None
            sql = f'DELETE FROM "{table_name}" WHERE "{pk_col}"=?'
            self.conn.execute(sql, (record_id,))
            actions.append({"sql": sql, "params": [record_id]})
            change = {
                "table": table_name,
                "pk": pk_col,
                "record_id": record_id,
                "op": "delete",
                "row": deleted_row,
                "family_id": data.get("family_id")
                or (deleted_row or {}).get("family_id"),
            }
            return change, actions

        columns = [col for col in column_names if col in data]
        quoted_cols = ", ".join(f'"{col}"' for col in columns)
        placeholders = ", ".join("?" for _ in columns)
        params = [data[col] for col in columns]
        record_id = data[pk_col]
        existed = (
            self.conn.execute(
                f'SELECT 1 FROM "{table_name}" WHERE "{pk_col}"=?', (record_id,)
            ).fetchone()
            is not None
        )

        if event["event_type"] == "catalog_version_upsert":
            update_cols = [col for col in columns if col != pk_col]
            set_clause = ", ".join(f'"{col}"=excluded."{col}"' for col in update_cols)
            sql = (
                f'INSERT INTO "{table_name}" ({quoted_cols}) VALUES ({placeholders}) '
                f'ON CONFLICT ("{pk_col}") DO UPDATE SET {set_clause}'
            )
        else:
            sql = f'INSERT INTO "{table_name}" ({quoted_cols}) VALUES ({placeholders})'
        self.conn.execute(sql, params)
        actions.append({"sql": sql, "params": params})

        raw = self.conn.execute(
            f'SELECT {select_cols} FROM "{table_name}" WHERE "{pk_col}"=?',
            (record_id,),
        ).fetchone()
        full_row = dict(zip(column_names, raw)) if raw else dict(data)
        op = (
            "update"
            if existed and event["event_type"] == "catalog_version_upsert"
            else "insert"
        )
        change = {
            "table": table_name,
            "pk": pk_col,
            "record_id": record_id,
            "op": op,
            "row": full_row,
            "family_id": full_row.get("family_id") or data.get("family_id"),
        }
        return change, actions

    def _check_immediate(
        self, event: dict[str, Any], change: dict[str, Any]
    ) -> dict[str, Any]:
        assert self.conn is not None
        table_name = event["table"]
        if event["event_type"] == "delete_fitment":
            return {"checked": [], "violations": []}
        constraints = immediate_constraints_for_table(self.schema, table_name)
        table_def = table_map(self.schema)[table_name]
        pk_col = table_def["primary_key"][0]
        row = change["row"]
        checked: list[dict[str, Any]] = []
        violations: list[dict[str, Any]] = []

        for uc in constraints["unique"]:
            cols = uc["columns"]
            key_values = [row.get(col) for col in cols]
            where = " AND ".join(f'"{col}"=?' for col in cols)
            existing = [
                item[0]
                for item in self.conn.execute(
                    f'SELECT "{pk_col}" FROM "{table_name}" WHERE {where}', key_values
                ).fetchall()
            ]
            duplicates = [rid for rid in existing if rid != row[pk_col]]
            field_path = f"{table_name}.({'+'.join(cols)})"
            checked.append(
                {
                    "constraint": uc["name"],
                    "timing": "IMMEDIATE",
                    "field_path": field_path,
                    "ok": not duplicates,
                    "detail": (
                        "唯一键无冲突"
                        if not duplicates
                        else f"与已有记录 {duplicates} 冲突"
                    ),
                }
            )
            if duplicates:
                violations.append(
                    {
                        "type": "immediate_unique",
                        "constraint": uc["name"],
                        "field_path": field_path,
                        "key": dict(zip(cols, key_values)),
                        "existing_records": duplicates,
                    }
                )

        for fk in constraints["foreign_keys"]:
            col = fk["columns"][0]
            value = row.get(col)
            if value is None:
                continue
            target_table = fk["references"]["table"]
            target_col = fk["references"]["columns"][0]
            found = self.conn.execute(
                f'SELECT 1 FROM "{target_table}" WHERE "{target_col}"=?', (value,)
            ).fetchone()
            field_path = f"{table_name}.{col} -> {target_table}.{target_col}"
            checked.append(
                {
                    "constraint": fk["name"],
                    "timing": "IMMEDIATE",
                    "field_path": field_path,
                    "ok": found is not None,
                    "detail": (
                        "被引用键存在"
                        if found
                        else f"被引用键 {value!r} 不存在"
                    ),
                }
            )
            if not found:
                violations.append(
                    {
                        "type": "immediate_fk",
                        "constraint": fk["name"],
                        "field_path": field_path,
                        "key": {col: value},
                        "missing_target": f"{target_table}.{target_col}",
                    }
                )
        return {"checked": checked, "violations": violations}

    def _rollback_savepoint(self, savepoint: str) -> None:
        assert self.conn is not None
        self.conn.execute(f'ROLLBACK TO SAVEPOINT "{savepoint}"')
        self.conn.execute(f'RELEASE SAVEPOINT "{savepoint}"')

    def _add_row_version(
        self, batch_id: str, event: dict[str, Any], change: dict[str, Any]
    ) -> dict[str, Any]:
        self.rv_seq += 1
        record = {
            "rv_id": f"RV-{self.rv_seq:05d}",
            "batch_id": batch_id,
            "version": None,
            "outcome": "pending",
            "stmt_seq": event["seq"],
            "event_id": event["event_id"],
            "event_type": event["event_type"],
            "scenario": event.get("scenario"),
            "table": change["table"],
            "record_id": change["record_id"],
            "op": change["op"],
            "family_id": change.get("family_id"),
            "row_hash": (
                row_hash(change["row"]) if change.get("row") is not None else None
            ),
            "row": change.get("row"),
        }
        self.row_versions.append(record)
        return record

    def _next_version(self, batch_id: str) -> int:
        version = self.version_index["current_version"] + 1
        self.version_index["current_version"] = version
        self.version_index["versions"].append(
            {"version": version, "batch_id": batch_id}
        )
        return version

    def run_batch(self, batch: dict[str, Any]) -> dict[str, Any]:
        assert self.conn is not None
        batch_id = batch["batch_id"]
        events = batch["events"]
        self.batch_seq += 1
        batch_tag = f"B{self.batch_seq}"
        self.diary.add(
            {
                "kind": "batch_begin",
                "batch_id": batch_id,
                "title": batch.get("title", batch_id),
                "event_count": len(events),
                "seed": self.seed,
            }
        )

        pre_snapshot = capture_snapshot(self.conn, self.schema)
        self.conn.execute("BEGIN")
        immediate_rejections: list[dict[str, Any]] = []
        batch_rv: list[dict[str, Any]] = []

        for event in events:
            seq = event["seq"]
            savepoint = f"sp_{batch_tag}_{seq}"
            self.conn.execute(f'SAVEPOINT "{savepoint}"')
            pending = self._pending_checks(event)
            entry: dict[str, Any] = {
                "kind": "statement",
                "batch_id": batch_id,
                "stmt_seq": seq,
                "event_id": event["event_id"],
                "event_type": event["event_type"],
                "scenario": event.get("scenario"),
                "title": event.get("note", ""),
                "pending_checks": pending,
            }
            try:
                change, actions = self._apply_event(event)
                immediate = self._check_immediate(event, change)
                if immediate["violations"]:
                    raise ImmediateViolation(immediate["checked"], immediate["violations"])
                self.conn.execute(f'RELEASE SAVEPOINT "{savepoint}"')
                entry["status"] = "applied"
                entry["sql_actions"] = actions
                entry["immediate_checks"] = immediate["checked"]
                self.origins[(change["table"], change["record_id"])] = {
                    "stmt_seq": seq,
                    "event_id": event["event_id"],
                    "event_type": event["event_type"],
                }
                rv = self._add_row_version(batch_id, event, change)
                batch_rv.append(rv)
            except ImmediateViolation as exc:
                self._rollback_savepoint(savepoint)
                rejection = {
                    "stmt_seq": seq,
                    "event_id": event["event_id"],
                    "event_type": event["event_type"],
                    "scenario": event.get("scenario"),
                    "violations": exc.violations,
                }
                immediate_rejections.append(rejection)
                entry["status"] = "aborted_event"
                entry["immediate_checks"] = exc.checked
                entry["error"] = "; ".join(
                    f"{v['constraint']} {v['field_path']} 违规" for v in exc.violations
                )
            except sqlite3.IntegrityError as exc:
                self._rollback_savepoint(savepoint)
                rejection = {
                    "stmt_seq": seq,
                    "event_id": event["event_id"],
                    "event_type": event["event_type"],
                    "scenario": event.get("scenario"),
                    "violations": [{"type": "sqlite_integrity", "detail": str(exc)}],
                }
                immediate_rejections.append(rejection)
                entry["status"] = "aborted_event"
                entry["error"] = f"SQLite 完整性错误：{exc}"
            self.diary.add(entry)

        candidate = capture_snapshot(self.conn, self.schema)
        validation = validate_deferred(
            self.schema,
            candidate,
            origins=self.origins,
            seed=self.seed,
            batch_id=batch_id,
        )
        validation["immediate_rejections"] = immediate_rejections
        validation["summary"]["immediate_rejection_count"] = len(immediate_rejections)
        self.diary.add(
            {
                "kind": "deferred_validation",
                "batch_id": batch_id,
                "validation_summary": validation["summary"],
                "report": "validation_report.json",
            }
        )

        decision = adjudicate(
            self.schema, candidate, validation, seed=self.seed, batch_id=batch_id
        )
        self.diary.add(
            {
                "kind": "adjudication",
                "batch_id": batch_id,
                "verdict": decision["verdict"],
                "reasons": decision["reasons"],
                "rollback_families": decision["rollback_families"],
                "affected_record_ids": decision["affected_record_ids"],
            }
        )
        family_report = build_family_report(self.schema, candidate, validation, decision)
        disposition = build_disposition_snapshot(candidate, decision)

        result: dict[str, Any] = {
            "batch": batch,
            "pre_snapshot": pre_snapshot,
            "candidate_snapshot": candidate,
            "validation": validation,
            "decision": decision,
            "family_report": family_report,
            "disposition": disposition,
            "immediate_rejections": immediate_rejections,
            "version": None,
            "committed_snapshot": None,
            "post_rollback_snapshot": None,
            "revalidation": None,
            "state_match_pre_txn": None,
            "delete_actions": [],
        }

        verdict = decision["verdict"]
        if verdict == "COMMIT_ALL":
            self.conn.execute("COMMIT")
            version = self._next_version(batch_id)
            committed = capture_snapshot(self.conn, self.schema)
            write_version_snapshot(
                self.run_dir,
                version,
                batch_id,
                self.seed,
                committed,
                note="无冲突整批提交",
            )
            for rv in batch_rv:
                rv["version"] = version
                rv["outcome"] = "committed"
            self.diary.add(
                {
                    "kind": "commit",
                    "batch_id": batch_id,
                    "version": version,
                    "snapshot_hash": committed["content_hash"],
                    "title": "全部校验通过，事务提交",
                }
            )
            result["version"] = version
            result["committed_snapshot"] = committed

        elif verdict == "PARTIAL_COMMIT":
            delete_actions = []
            for family_id in decision["rollback_families"]:
                for table_name in ("fitments", "parts"):
                    sql = f'DELETE FROM "{table_name}" WHERE "family_id"=?'
                    cursor = self.conn.execute(sql, (family_id,))
                    delete_actions.append(
                        {
                            "table": table_name,
                            "family_id": family_id,
                            "sql": sql,
                            "params": [family_id],
                            "rowcount": cursor.rowcount,
                        }
                    )
            result["delete_actions"] = delete_actions
            self.diary.add(
                {
                    "kind": "family_rollback_executed",
                    "batch_id": batch_id,
                    "title": "在事务内删除被隔离部件族的暂存行",
                    "sql_actions": delete_actions,
                }
            )
            remaining = capture_snapshot(self.conn, self.schema)
            revalidation = validate_deferred(
                self.schema,
                remaining,
                origins=self.origins,
                seed=self.seed,
                batch_id=batch_id,
            )
            result["revalidation"] = revalidation
            if has_hard_conflicts(revalidation):
                self.conn.execute("ROLLBACK")
                post = capture_snapshot(self.conn, self.schema)
                result["post_rollback_snapshot"] = post
                result["state_match_pre_txn"] = snapshots_equal(pre_snapshot, post)
                for rv in batch_rv:
                    rv["outcome"] = "rolled_back"
                decision["verdict"] = "FULL_ROLLBACK"
                decision["reasons"].append(
                    {
                        "code": "post_isolation_revalidation_failed",
                        "message": "族级回滚后重校验仍发现硬冲突，升级为整体回滚。",
                        "evidence": revalidation["summary"],
                    }
                )
                disposition = build_disposition_snapshot(candidate, decision)
                result["disposition"] = disposition
                self.diary.add(
                    {
                        "kind": "rollback",
                        "batch_id": batch_id,
                        "title": "隔离后重校验失败，整体回滚",
                        "state_match_pre_txn": result["state_match_pre_txn"],
                    }
                )
            else:
                self.conn.execute("COMMIT")
                version = self._next_version(batch_id)
                committed = capture_snapshot(self.conn, self.schema)
                write_version_snapshot(
                    self.run_dir,
                    version,
                    batch_id,
                    self.seed,
                    committed,
                    note=f"部分提交：回滚族 {decision['rollback_families']}",
                )
                rollback_families = set(decision["rollback_families"])
                for rv in batch_rv:
                    if rv.get("family_id") in rollback_families:
                        rv["outcome"] = "rolled_back"
                    else:
                        rv["version"] = version
                        rv["outcome"] = "committed"
                self.diary.add(
                    {
                        "kind": "commit",
                        "batch_id": batch_id,
                        "version": version,
                        "snapshot_hash": committed["content_hash"],
                        "title": f"部分提交完成，回滚族 {sorted(rollback_families)}",
                    }
                )
                result["version"] = version
                result["committed_snapshot"] = committed
        else:
            self.conn.execute("ROLLBACK")
            post = capture_snapshot(self.conn, self.schema)
            match = snapshots_equal(pre_snapshot, post)
            result["post_rollback_snapshot"] = post
            result["state_match_pre_txn"] = match
            for rv in batch_rv:
                rv["outcome"] = "rolled_back"
            self.diary.add(
                {
                    "kind": "rollback",
                    "batch_id": batch_id,
                    "title": "裁决整体回滚，事务撤销且不消耗版本号",
                    "state_match_pre_txn": match,
                }
            )
        return result

    def write_batch_artifacts(
        self, batch: dict[str, Any], result: dict[str, Any]
    ) -> None:
        batch_id = batch["batch_id"]
        batch_dir = self.run_dir / "batches" / batch_id
        batch_dir.mkdir(parents=True, exist_ok=True)
        write_json(batch_dir / "validation_report.json", result["validation"])
        write_json(batch_dir / "adjudication.json", result["decision"])
        write_json(batch_dir / "family_integrity_report.json", result["family_report"])
        write_json(batch_dir / "pre_snapshot.json", result["pre_snapshot"])
        write_json(batch_dir / "candidate_snapshot.json", result["candidate_snapshot"])
        write_json(batch_dir / "disposition_snapshot.json", result["disposition"])
        if result["revalidation"] is not None:
            write_json(batch_dir / "revalidation_report.json", result["revalidation"])
        if result["post_rollback_snapshot"] is not None:
            write_json(
                batch_dir / "post_rollback_snapshot.json",
                result["post_rollback_snapshot"],
            )
        write_jsonl(batch_dir / "diary.jsonl", self.diary.entries_for_batch(batch_id))
        (batch_dir / "family_integrity_report.md").write_text(
            render_family_report_markdown(result["family_report"]), encoding="utf-8"
        )

        if batch.get("primary"):
            write_json(self.run_dir / "validation_report.json", result["validation"])
            write_json(self.run_dir / "adjudication.json", result["decision"])
            write_json(
                self.run_dir / "family_integrity_report.json",
                result["family_report"],
            )
            (self.run_dir / "family_integrity_report.md").write_text(
                render_family_report_markdown(result["family_report"]), encoding="utf-8"
            )
            write_json(self.run_dir / "pre_txn_snapshot.json", result["pre_snapshot"])
            write_json(
                self.run_dir / "candidate_snapshot.json",
                result["candidate_snapshot"],
            )
            write_json(
                self.run_dir / "disposition_snapshot.json",
                result["disposition"],
            )
            if result["committed_snapshot"] is not None:
                write_json(
                    self.run_dir / "post_commit_snapshot.json",
                    result["committed_snapshot"],
                )
            if result["post_rollback_snapshot"] is not None:
                write_json(
                    self.run_dir / "post_rollback_snapshot.json",
                    result["post_rollback_snapshot"],
                )

    def write_master_outputs(
        self, bundle: dict[str, Any], results: list[dict[str, Any]]
    ) -> dict[str, Any]:
        self.diary.write_jsonl(self.run_dir / "check_diary.jsonl")
        (self.run_dir / "check_diary.md").write_text(
            render_diary_markdown(
                self.diary.entries,
                title=f"导入检查日记（场景 {self.scenario}，种子 {self.seed}）",
            ),
            encoding="utf-8",
        )
        write_jsonl(self.run_dir / "row_versions.jsonl", self.row_versions)
        write_version_index(self.run_dir, self.version_index)

        summary = {
            "scenario": self.scenario,
            "seed": self.seed,
            "schema_name": self.schema["schema_name"],
            "diary_entry_count": len(self.diary.entries),
            "diary_chain_valid": self.diary.verify_chain(),
            "row_version_count": len(self.row_versions),
            "versions": list(self.version_index["versions"]),
            "current_version": self.version_index["current_version"],
            "batches": [
                {
                    "batch_id": item["batch"]["batch_id"],
                    "title": item["batch"].get("title"),
                    "event_count": len(item["batch"]["events"]),
                    "verdict": item["decision"]["verdict"],
                    "version": item["version"],
                    "validation_summary": item["validation"]["summary"],
                    "state_match_pre_txn": item["state_match_pre_txn"],
                    "immediate_rejection_count": len(item["immediate_rejections"]),
                    "rollback_families": item["decision"]["rollback_families"],
                }
                for item in results
            ],
        }
        write_json(self.run_dir / "run_summary.json", summary)
        return summary


def run_pipeline(
    run_dir: str | Path, schema: dict[str, Any], bundle: dict[str, Any]
) -> dict[str, Any]:
    pipeline = ImportPipeline(run_dir, schema, bundle["seed"], bundle["scenario"])
    try:
        pipeline.prepare(bundle["event_files"])
        results = [pipeline.run_batch(batch) for batch in bundle["batches"]]
        for batch, result in zip(bundle["batches"], results):
            pipeline.write_batch_artifacts(batch, result)
        summary = pipeline.write_master_outputs(bundle, results)
        return summary
    finally:
        pipeline.close()
