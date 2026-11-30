from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .codec import stable_json
from .errors import InputError
from .model import InputSet
from .parser import parse_inputs
from .planner import ExpansionAnalysis, ExpansionPlanner
from .storage import SQLiteRepository


class ExpansionEngine:
    def __init__(
        self,
        inputs: InputSet,
        *,
        max_stripes_per_batch: int = 2,
        max_bytes_per_batch: int = 1 << 20,
        repair_recoverable: bool = True,
    ) -> None:
        self.inputs = inputs
        self.planner = ExpansionPlanner(
            inputs,
            max_stripes_per_batch=max_stripes_per_batch,
            max_bytes_per_batch=max_bytes_per_batch,
            repair_recoverable=repair_recoverable,
        )
        self.analysis: ExpansionAnalysis | None = None

    @classmethod
    def from_files(
        cls,
        layout_path: str | Path,
        snapshots_path: str | Path | None = None,
        writes_path: str | Path | None = None,
        **kwargs: Any,
    ) -> "ExpansionEngine":
        return cls(
            parse_inputs(layout_path, snapshots_path, writes_path),
            **kwargs,
        )

    def analyze(self) -> ExpansionAnalysis:
        if self.analysis is None:
            self.analysis = self.planner.build()
        return self.analysis

    def run(
        self,
        db_path: str | Path,
        *,
        out_dir: str | Path | None = None,
        max_batches: int | None = None,
        restart: bool = False,
        include_content: bool = False,
    ) -> dict[str, Any]:
        if max_batches is not None and max_batches < 0:
            raise InputError("max_batches cannot be negative")
        analysis = self.analyze()
        config = {
            "max_stripes_per_batch": self.planner.max_stripes_per_batch,
            "max_bytes_per_batch": self.planner.max_bytes_per_batch,
            "repair_recoverable": self.planner.repair_recoverable,
            "protocol": 1,
        }
        with SQLiteRepository(db_path) as repository:
            state = repository.prepare_run(
                analysis,
                config=config,
                restart=restart,
            )
            if state.reused and stable_json(state.plan) != stable_json(
                analysis.batch_plan
            ):
                self.planner.adopt_batch_plan(state.plan, analysis)
                repository.refresh_analysis_records(analysis)
            plan = state.plan
            completed = set(
                repository.completed_batch_numbers(
                    state.volume_id, state.target_layout_version
                )
            )
            executed_this_run = 0
            for batch in plan["batches"]:
                batch_no = int(batch["batch_no"])
                if batch_no in completed:
                    continue
                if (
                    max_batches is not None
                    and executed_this_run >= max_batches
                ):
                    break
                inserted = repository.complete_batch(
                    state.volume_id,
                    state.target_layout_version,
                    batch,
                )
                if inserted:
                    completed.add(batch_no)
                    executed_this_run += 1
            all_complete = len(completed) == len(plan["batches"])
            if all_complete:
                repository.mark_complete(
                    state.volume_id, state.target_layout_version
                )
            batches = repository.get_batches(
                state.volume_id, state.target_layout_version
            )
            latest_batch = repository.latest_completed_batch(state.volume_id)
            run_record = repository.get_run(
                state.volume_id, state.target_layout_version
            )

        progress = {
            "run_status": (
                run_record["status"] if run_record is not None else "unknown"
            ),
            "completed_batch_numbers": sorted(completed),
            "pending_batch_numbers": sorted(
                set(range(len(plan["batches"]))) - completed
            ),
            "all_batches_complete": all_complete,
            "executed_this_run": executed_this_run,
            "latest_completed_batch": (
                {
                    "batch_no": int(latest_batch["batch_no"]),
                    "target_layout_version": int(
                        latest_batch["target_layout_version"]
                    ),
                    "migrated_stripe_ids": json.loads(
                        latest_batch["migrated_stripe_ids_json"]
                    ),
                    "completed_data_blocks": json.loads(
                        latest_batch["completed_data_blocks_json"]
                    ),
                    "parity_recomputed": bool(
                        latest_batch["parity_recomputed"]
                    ),
                    "next_stripe_index": int(
                        latest_batch["next_stripe_index"]
                    ),
                    "next_batch_no": int(latest_batch["next_batch_no"]),
                    "bytes_total": int(latest_batch["bytes_total"]),
                }
                if latest_batch is not None
                else None
            ),
            "batches": [
                {
                    "batch_no": int(batch["batch_no"]),
                    "completed": bool(batch["completed"]),
                    "migrated_stripe_ids": json.loads(
                        batch["migrated_stripe_ids_json"]
                    ),
                    "completed_data_blocks": json.loads(
                        batch["completed_data_blocks_json"]
                    ),
                    "parity_recomputed": bool(batch["parity_recomputed"]),
                    "parity_block_ids": json.loads(
                        batch["parity_block_ids_json"]
                    ),
                    "next_stripe_index": int(batch["next_stripe_index"]),
                    "next_batch_no": int(batch["next_batch_no"]),
                    "bytes_total": int(batch["bytes_total"]),
                    "status": batch["status"],
                }
                for batch in batches
            ],
        }
        result = self._build_result(
            analysis,
            plan=plan,
            progress=progress,
            include_content=include_content,
        )
        if out_dir is not None:
            self._write_reports(Path(out_dir), result)
        return result

    def _build_result(
        self,
        analysis: ExpansionAnalysis,
        *,
        plan: dict[str, Any],
        progress: dict[str, Any],
        include_content: bool,
    ) -> dict[str, Any]:
        target_layout = analysis.target_layout
        anomalies_by_reason: dict[str, list[dict[str, Any]]] = {}
        for anomaly in analysis.anomalies:
            anomalies_by_reason.setdefault(anomaly["reason"], []).append(
                {
                    "stripe_id": anomaly.get("stripe_id"),
                    "block_id": anomaly.get("block_id"),
                    "position": anomaly.get("position"),
                    "disk_id": anomaly.get("disk_id"),
                    "detail": anomaly.get("detail", ""),
                }
            )
        completed_batches = set(progress["completed_batch_numbers"])
        active_writes: list[dict[str, Any]] = []
        for outcome in analysis.write_outcomes:
            item = dict(outcome)
            item["pending_migration"] = bool(
                item.get("content_applied", True)
            ) and any(
                int(batch_no) not in completed_batches
                for batch_no in item.get("batch_numbers", [])
            )
            item["requires_migration_before_write"] = (
                item.get("handling") == "migrate_before_write"
            )
            active_writes.append(item)
        return {
            "volume_id": analysis.inputs.layout.volume_id,
            "source_layout_version": analysis.inputs.layout.layout_version,
            "target_layout_version": target_layout.layout_version,
            "source_fingerprint": analysis.inputs.fingerprint(),
            "input": {
                "source_layout": analysis.inputs.layout.to_dict(
                    include_content=include_content
                ),
                "snapshots": [
                    snapshot.to_dict()
                    for snapshot in analysis.inputs.snapshots
                ],
                "writes": [
                    write.to_dict() for write in analysis.inputs.writes
                ],
            },
            "new_layout": target_layout.to_dict(
                include_content=include_content
            ),
            "affected_stripes": analysis.affected_stripes,
            "stripe_mappings": analysis.stripe_mappings,
            "migration_plan": plan,
            "batch_progress": progress,
            "hash_report": analysis.hash_report,
            "snapshot_protection": analysis.snapshot_protection,
            "capacity_ledger": analysis.capacity_ledger,
            "parity_recalculation": {
                "algorithm": "xor",
                "changes": analysis.parity_summaries,
            },
            "recovery": analysis.recovery_results,
            "active_writes": active_writes,
            "anomalies": analysis.anomalies,
            "anomaly_ledger": {
                "total": len(analysis.anomalies),
                "by_reason": {
                    reason: {
                        "count": len(items),
                        "blocks": items,
                    }
                    for reason, items in sorted(anomalies_by_reason.items())
                },
            },
            "accounting_checks": {
                "migration_total_matches_batch_plan": (
                    analysis.capacity_ledger["migration_total_bytes"]
                    == sum(
                        int(batch["total_bytes"])
                        for batch in plan["batches"]
                    )
                ),
                "migration_data_total_matches_batch_plan": (
                    analysis.capacity_ledger["migration_data_total_bytes"]
                    == sum(
                        int(batch["data_bytes"])
                        for batch in plan["batches"]
                    )
                ),
                "snapshot_protected_count_matches_list": (
                    analysis.capacity_ledger["snapshot_protected_block_count"]
                    == len(
                        analysis.snapshot_protection["summary"][
                            "protected_block_ids"
                        ]
                    )
                ),
                "snapshot_protected_count_matches_flat_list": (
                    analysis.capacity_ledger["snapshot_protected_block_count"]
                    == len(
                        analysis.snapshot_protection["summary"][
                            "protected_blocks"
                        ]
                    )
                ),
            },
        }

    def _write_reports(self, out_dir: Path, result: dict[str, Any]) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        reports = {
            "affected_stripes.json": {
                "volume_id": result["volume_id"],
                "target_layout_version": result["target_layout_version"],
                "affected_stripes": result["affected_stripes"],
            },
            "migration_plan.json": result["migration_plan"],
            "new_layout.json": result["new_layout"],
            "hash_report.json": result["hash_report"],
            "snapshot_protection.json": result["snapshot_protection"],
            "capacity_ledger.json": result["capacity_ledger"],
            "recovery_report.json": result["recovery"],
            "anomaly_ledger.json": result["anomaly_ledger"],
            "expansion_result.json": result,
        }
        for filename, payload in reports.items():
            temporary = out_dir / f".{filename}.tmp"
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(
                    payload,
                    handle,
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                )
                handle.write("\n")
            temporary.replace(out_dir / filename)

