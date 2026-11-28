from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from . import SEED
from .baseline import build_baseline
from .database import (
    compute_state_hash,
    connect,
    get_state,
    initialize_database,
    insert_seed_rows,
    rollback_to,
    run_migration,
    state_consistency,
)
from .generator import generate_events, generate_snapshot, plan_batches
from .reports import (
    export_clean_verification,
    export_clean_vs_resumed,
    export_dispositions,
    export_plan,
    export_resumed_verification,
    export_rollback_resume,
    export_summary,
    export_write_attribution,
    write_json,
    write_jsonl,
)
from .schema import build_schema_documents


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.state_dir = self.root / "state"
        self.schema_dir = self.root / "schemas"
        self.seed_dir = self.root / "seed"
        self.report_dir = self.root / "reports"
        self.orders_db = self.state_dir / "orders.db"
        self.baseline_db = self.state_dir / "baseline.db"
        self.clean_db = self.state_dir / "clean_full.db"

    def prepare_dirs(self) -> None:
        for directory in (
            self.state_dir,
            self.schema_dir,
            self.seed_dir,
            self.report_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def initialize(self, force: bool = True) -> dict[str, Any]:
        self.prepare_dirs()
        if force:
            for path in (
                self.orders_db,
                self.baseline_db,
                self.clean_db,
            ):
                if path.exists():
                    path.unlink()
            for path in self.report_dir.glob("*"):
                if path.is_file():
                    path.unlink()

        schemas = build_schema_documents()
        for version, document in schemas.items():
            write_json(self.schema_dir / f"{version}.json", document)

        snapshot_rows = generate_snapshot()
        events = generate_events()
        write_jsonl(self.seed_dir / "legacy_orders.jsonl", snapshot_rows)
        write_jsonl(self.seed_dir / "events.jsonl", events)
        batch_plan = plan_batches(snapshot_rows)
        manifest = {
            "seed": SEED,
            "schema_versions": list(schemas),
            "snapshot_rows": len(snapshot_rows),
            "events": len(events),
            "batches": len(batch_plan),
            "files": {},
        }
        for path in (
            self.schema_dir / "v1_opening.json",
            self.schema_dir / "v2_delivery.json",
            self.schema_dir / "v3_redesign.json",
            self.seed_dir / "legacy_orders.jsonl",
            self.seed_dir / "events.jsonl",
        ):
            manifest["files"][str(path.relative_to(self.root))] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        write_json(self.seed_dir / "manifest.json", manifest)

        initialize_database(self.orders_db)
        conn = connect(self.orders_db)
        try:
            conn.execute("BEGIN")
            insert_seed_rows(conn, snapshot_rows)
            initial_hash = compute_state_hash(conn)
            conn.execute(
                "UPDATE migration_state SET state_hash = ? WHERE id = 1",
                (initial_hash,),
            )
            conn.commit()
        finally:
            conn.close()
        export_plan(self.root, snapshot_rows)
        return manifest

    def ensure_initialized(self) -> None:
        if not self.orders_db.exists():
            self.initialize(force=True)

    def load_snapshot(self) -> list[dict[str, Any]]:
        return [
            json.loads(line)
            for line in (self.seed_dir / "legacy_orders.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]

    def load_events(self) -> list[dict[str, Any]]:
        return [
            json.loads(line)
            for line in (self.seed_dir / "events.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]

    def load_batches(self) -> list[dict[str, Any]]:
        plan = json.loads(
            (self.report_dir / "batch_plan.json").read_text(encoding="utf-8")
        )
        return plan["batches"]

    def load_schema_mapping(self) -> dict[str, Any]:
        return json.loads(
            (self.report_dir / "schema_mapping.json").read_text(encoding="utf-8")
        )

    def reset_migration_db(self) -> None:
        snapshot_rows = self.load_snapshot()
        initialize_database(self.orders_db)
        conn = connect(self.orders_db)
        try:
            conn.execute("BEGIN")
            insert_seed_rows(conn, snapshot_rows)
            initial_hash = compute_state_hash(conn)
            conn.execute(
                "UPDATE migration_state SET state_hash = ? WHERE id = 1",
                (initial_hash,),
            )
            conn.commit()
        finally:
            conn.close()

    def run_migration(self, **kwargs: Any) -> dict[str, Any]:
        self.ensure_initialized()
        conn = connect(self.orders_db)
        try:
            return run_migration(conn, self.load_batches(), self.load_events(), **kwargs)
        finally:
            conn.close()

    def rollback_to(self, target_batch: int) -> list[dict[str, Any]]:
        conn = connect(self.orders_db)
        try:
            return rollback_to(conn, target_batch)
        finally:
            conn.close()

    def status(self) -> dict[str, Any]:
        self.ensure_initialized()
        conn = connect(self.orders_db)
        try:
            return state_consistency(conn, len(self.load_batches()))
        finally:
            conn.close()

    def run_demo(self) -> dict[str, Any]:
        manifest = self.initialize(force=True)
        snapshot_rows = self.load_snapshot()
        events = self.load_events()

        clean_result = self.run_migration()
        if clean_result["status"] != "COMPLETE":
            raise RuntimeError(f"clean migration did not complete: {clean_result}")
        shutil.copy2(self.orders_db, self.clean_db)
        clean_verification = export_clean_verification(
            self.root,
            self.baseline_db,
            self.clean_db,
            snapshot_rows,
            events,
        )

        self.reset_migration_db()
        failed_result = self.run_migration(fail_batch=3)
        interrupted_result = self.run_migration(interrupt_batch=4)
        rollback_records = self.rollback_to(0)
        resumed_result = self.run_migration()
        if resumed_result["status"] != "COMPLETE":
            raise RuntimeError(f"resumed migration did not complete: {resumed_result}")

        resumed_verification = export_resumed_verification(
            self.root,
            self.baseline_db,
            self.orders_db,
        )
        clean_vs_resumed = export_clean_vs_resumed(
            self.root,
            self.clean_db,
            self.orders_db,
        )
        conn = connect(self.orders_db)
        try:
            consistency = state_consistency(conn, len(self.load_batches()))
            attribution = export_write_attribution(self.root, conn)
            dispositions = export_dispositions(
                self.root,
                conn,
                self.load_schema_mapping(),
                snapshot_rows,
                events,
            )
            rollback_report = export_rollback_resume(
                self.root,
                conn,
                len(self.load_batches()),
            )
            state = get_state(conn)
            counts = {
                "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                "items": conn.execute("SELECT COUNT(*) FROM order_items").fetchone()[0],
                "quarantine": conn.execute(
                    "SELECT COUNT(*) FROM quarantine_items"
                ).fetchone()[0],
                "attributed_events": len(attribution),
            }
        finally:
            conn.close()

        result = {
            "seed": SEED,
            "manifest": manifest,
            "scenario": {
                "clean_migration": clean_result["status"],
                "injected_failure": failed_result["status"],
                "injected_interruption": interrupted_result["status"],
                "rollback_records": rollback_records,
                "rollback_target": 0,
                "resumed_migration": resumed_result["status"],
            },
            "checks": {
                "clean_baseline_passed": clean_verification["passed"],
                "resumed_baseline_passed": resumed_verification["passed"],
                "clean_vs_resumed_passed": clean_vs_resumed["passed"],
                "state_consistency_passed": consistency["ok"],
                "no_half_migrated_rows": (
                    dispositions["summary"]["half_migrated_rows"] == 0
                ),
                "view_checkpoint_consistent": (
                    consistency["view_matches_checkpoint"]
                    and consistency["view_generation_matches_committed_batch"]
                ),
            },
            "counts": counts,
            "hashes": {
                "clean_state_hash": clean_verification["actual_state_hash"],
                "resumed_state_hash": state["state_hash"],
                "resumed_actual_state_hash": resumed_verification[
                    "actual_state_hash"
                ],
                "baseline_state_hash": resumed_verification[
                    "expected_state_hash"
                ],
            },
            "rollback_resume": rollback_report["summary"],
        }
        export_summary(self.root, result)
        return result

