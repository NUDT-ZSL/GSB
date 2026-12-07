from __future__ import annotations

from pathlib import Path
from typing import Any

from .model import digest_json, read_json, write_json


INDEX_SCHEMA = "woodgrade-history-index-v1"
VERSION_SCHEMA = "woodgrade-history-version-v1"
RUN_SCHEMA = "woodgrade-history-run-v1"


class HistoryStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.index_path = self.root / "index.json"
        self.runs_dir = self.root / "runs"
        if self.index_path.is_file():
            self.index = read_json(self.index_path)
            if not isinstance(self.index, dict):
                raise ValueError("history index must contain a JSON object")
        else:
            self.index = {
                "schema": INDEX_SCHEMA,
                "versions": [],
                "runs": [],
                "latest_version": 0,
                "latest_input_digest": None,
            }
        self.index.setdefault("versions", [])
        self.index.setdefault("runs", [])
        self.index.setdefault("latest_version", 0)
        self.index.setdefault("latest_input_digest", None)

    def _next_version(self) -> int:
        existing = [
            int(item.get("version", 0))
            for item in self.index["versions"]
            if isinstance(item, dict)
        ]
        return max(existing, default=0) + 1

    def _write_index(self) -> None:
        self.index["latest_version"] = max(
            (
                int(item.get("version", 0))
                for item in self.index["versions"]
                if isinstance(item, dict)
            ),
            default=0,
        )
        write_json(self.index_path, self.index)

    def _find_version(self, input_digest: str) -> dict[str, Any] | None:
        for item in self.index["versions"]:
            if isinstance(item, dict) and item.get("input_digest") == input_digest:
                return item
        return None

    def record_run(
        self,
        input_snapshot: dict[str, Any],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        input_digest = digest_json(input_snapshot)
        existing = self._find_version(input_digest)
        previous_digest = self.index.get("latest_input_digest")
        previous_version = self.index.get("latest_version", 0)

        if existing is None:
            version = self._next_version()
            version_record = {
                "schema": VERSION_SCHEMA,
                "version": version,
                "input_digest": input_digest,
                "previous_version": previous_version or None,
                "previous_input_digest": previous_digest,
                "content_changed_from_previous": bool(previous_digest)
                and previous_digest != input_digest,
                "input_snapshot": input_snapshot,
                "validation": result.get("validation"),
                "failure_snapshots": [
                    {
                        "event_index": event["event_index"],
                        "event_id": event["event_id"],
                        "time": event["time"],
                        "event_type": event["event_type"],
                        "target": event["target"],
                        "active_faults": event["active_faults"],
                        "failed_services": event["failed_services"],
                        "affected_sections": event["affected_sections"],
                        "weighted_availability_loss": event[
                            "weighted_availability_loss"
                        ],
                        "blocked_detection_window": event["detection_window"],
                    }
                    for event in result["simulation"]["events"]
                ],
                "plan_selection": {
                    "recommended_plan": result["plans"]["recommended_plan"],
                    "reason": result["plans"]["recommendation_reason"],
                    "comparison_table": result["plans"]["comparison_table"],
                    "threshold_sensitivity": result["plans"]["threshold_sensitivity"],
                },
                "recovery_sequence": {
                    "ordered_actions": result["recovery"]["ordered_actions"],
                    "validation": result["recovery"]["validation"],
                    "source_event_order": result["recovery"]["source_event_order"],
                },
                "acceptance": result.get("acceptance"),
            }
            filename = f"version-{version:04d}-{input_digest[:12]}.json"
            write_json(self.root / filename, version_record)
            version_item = {
                "version": version,
                "input_digest": input_digest,
                "file": filename,
                "previous_version": previous_version or None,
                "content_changed_from_previous": bool(previous_digest)
                and previous_digest != input_digest,
                "recommended_plan": result["plans"]["recommended_plan"],
                "status": result.get("acceptance", {}).get("status"),
            }
            self.index["versions"].append(version_item)
            self.index["latest_version"] = version
            self.index["latest_input_digest"] = input_digest
            mode = "created"
        else:
            version = int(existing["version"])
            version_item = existing
            mode = "reused"

        run_index = len(self.index["runs"]) + 1
        result_summary = {
            "acceptance": result.get("acceptance"),
            "simulation_summary": result.get("simulation", {}).get("summary"),
            "recommended_plan": result.get("plans", {}).get("recommended_plan"),
            "verification_consistent": result.get("verification", {}).get("consistent"),
            "recovery_feasible": result.get("recovery", {})
            .get("validation", {})
            .get("feasible"),
        }
        run_record = {
            "schema": RUN_SCHEMA,
            "run_index": run_index,
            "input_digest": input_digest,
            "version": version,
            "mode": mode,
            "result_digest": digest_json(result_summary),
            "summary": result_summary,
        }
        filename = f"run-{run_index:04d}.json"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        write_json(self.runs_dir / filename, run_record)
        self.index["runs"].append(
            {
                "run_index": run_index,
                "version": version,
                "input_digest": input_digest,
                "mode": mode,
                "file": f"runs/{filename}",
            }
        )
        self._write_index()
        return {
            "version": version,
            "mode": mode,
            "content_changed": mode == "created"
            and bool(previous_digest)
            and previous_digest != input_digest,
            "input_digest": input_digest,
            "version_file": version_item.get("file"),
            "index_file": str(self.index_path),
            "run_index": run_index,
            "run_file": f"runs/{filename}",
            "history_versions": len(self.index["versions"]),
        }
