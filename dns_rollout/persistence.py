"""Versioned local review store for attribution, pairs, chains and decisions."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .analyzer import write_analysis_outputs
from .io_utils import read_json, read_jsonl_records, safe_path_segment, utc_stamp, write_json, write_jsonl


class ReviewStore:
    def __init__(self, root: str | Path = "review_store", service_id: str = "dns-resolution"):
        self.root = Path(root)
        self.service_id = service_id
        self.service_dir = self.root / safe_path_segment(service_id)

    def _batch_root(self, batch_id: str, release_id: str) -> Path:
        return (
            self.service_dir
            / "batches"
            / safe_path_segment(batch_id)
            / "releases"
            / safe_path_segment(release_id)
        )

    def persist_analysis(
        self,
        result: dict[str, Any],
        *,
        run_id: str,
        submitted_at: datetime,
        input_paths: dict[str, Path] | None = None,
    ) -> dict[str, Any]:
        stamp = utc_stamp(submitted_at)
        run_dir = self.service_dir / "runs" / safe_path_segment(run_id)
        output_paths = write_analysis_outputs(result, run_dir)

        attribution_batches = {
            (batch["release_id"], batch["batch_id"]): batch
            for batch in result["batch_attribution"]["batches"]
        }
        batch_versions: list[dict[str, Any]] = []

        for decision in result["batch_decisions"]:
            key = (decision["release_id"], decision["batch_id"])
            attribution_batch = attribution_batches.get(key, {})
            pairs = [
                pair for pair in result["associations"]
                if (pair["release_id"], pair["batch_id"]) == key
            ]
            chains = [
                chain for chain in result["causal_chains"]
                if (chain["release_id"], chain["batch_id"]) == key
            ]
            evidence = decision.get("evidence", {})
            alert_ids = set(evidence.get("alert_ids", [])) | set(evidence.get("established_alert_ids", []))
            load_errors = [
                error for error in result.get("load_errors", [])
                if error.get("batch_id") == decision["batch_id"]
                or error.get("alert_id") in alert_ids
                or error.get("instance_id") in set(evidence.get("governed_instance_ids", []))
                or error.get("instance_id") in set(evidence.get("excluded_instance_ids", []))
            ]
            version_record = self._persist_batch_bundle(
                decision=decision,
                attribution_batch=attribution_batch,
                pairs=pairs,
                chains=chains,
                load_errors=load_errors,
                run_id=run_id,
                submitted_at=submitted_at,
                stamp=stamp,
            )
            batch_versions.append(version_record)

        index = {
            "service_id": self.service_id,
            "store_root": str(self.root),
            "updated_at": submitted_at.isoformat(),
            "run_id": run_id,
            "runs_dir": str(run_dir),
            "batch_version_count": len(batch_versions),
            "batch_versions": batch_versions,
        }
        write_json(self.service_dir / "index.json", index)
        return {
            "store_root": str(self.root),
            "service_dir": str(self.service_dir),
            "run_dir": str(run_dir),
            "output_paths": {name: str(path) for name, path in output_paths.items()},
            "batch_versions": batch_versions,
        }

    def _persist_batch_bundle(
        self,
        *,
        decision: dict[str, Any],
        attribution_batch: dict[str, Any],
        pairs: list[dict[str, Any]],
        chains: list[dict[str, Any]],
        load_errors: list[dict[str, Any]],
        run_id: str,
        submitted_at: datetime,
        stamp: str,
    ) -> dict[str, Any]:
        batch_root = self._batch_root(decision["batch_id"], decision["release_id"])
        batch_root.mkdir(parents=True, exist_ok=True)

        versions = []
        for directory in batch_root.glob("submission-*__v*"):
            match = re.search(r"__v(\d+)$", directory.name)
            if match:
                versions.append(int(match.group(1)))
        version = max(versions, default=0) + 1
        directory_name = f"submission-{stamp}__{safe_path_segment(run_id)}__v{version:03d}"
        version_dir = batch_root / directory_name
        version_dir.mkdir(parents=True, exist_ok=False)

        files = {
            "decision": write_json(version_dir / "decision.json", decision),
            "batch_attribution": write_json(
                version_dir / "batch_attribution.json", attribution_batch
            ),
            "associations": write_jsonl(version_dir / "associations.jsonl", pairs),
            "causal_chains": write_jsonl(version_dir / "causal_chains.jsonl", chains),
            "attribution_conflicts": write_jsonl(
                version_dir / "attribution_conflicts.jsonl",
                attribution_batch.get("conflicts", []),
            ),
            "load_errors": write_jsonl(version_dir / "load_errors.jsonl", load_errors),
        }
        bundle_manifest = {
            "schema": "dns-rollout-review-bundle/1",
            "service_id": self.service_id,
            "release_id": decision["release_id"],
            "batch_id": decision["batch_id"],
            "batch_seq": decision.get("batch_seq"),
            "version": version,
            "version_label": f"v{version:03d}",
            "submitted_at": submitted_at.isoformat(),
            "submitted_stamp": stamp,
            "run_id": run_id,
            "directory_name": directory_name,
            "decision": decision["decision"],
            "decision_label_zh": decision.get("decision_label_zh"),
            "gate_status": decision.get("gate_status"),
            "alert_ids": decision.get("evidence", {}).get("alert_ids", []),
            "probe_failure_sequences": decision.get("evidence", {}).get(
                "probe_failure_sequences", []
            ),
            "established_chain_ids": decision.get("evidence", {}).get(
                "established_chain_ids", []
            ),
            "files": {name: path.name for name, path in files.items()},
        }
        write_json(version_dir / "manifest.json", bundle_manifest)

        history_record = {
            **bundle_manifest,
            "version_dir": str(version_dir),
            "manifest_path": str(version_dir / "manifest.json"),
            "decision_path": str(version_dir / "decision.json"),
            "associations_path": str(version_dir / "associations.jsonl"),
            "causal_chains_path": str(version_dir / "causal_chains.jsonl"),
        }
        with (batch_root / "history.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(history_record, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
        write_json(batch_root / "latest.json", history_record)
        return history_record

    def list_history(self, batch_id: str, release_id: str | None = None) -> list[dict[str, Any]]:
        if release_id:
            roots = [self._batch_root(batch_id, release_id)]
        else:
            batch_base = self.service_dir / "batches" / safe_path_segment(batch_id) / "releases"
            roots = [path for path in batch_base.glob("*") if path.is_dir()] if batch_base.exists() else []
        records: list[dict[str, Any]] = []
        for root in sorted(roots):
            history_path = root / "history.jsonl"
            if history_path.exists():
                for line in history_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        records.append(json.loads(line))
        records.sort(key=lambda item: (item.get("release_id", ""), item.get("version", 0)))
        return records

    def load_bundle(self, record: dict[str, Any]) -> dict[str, Any]:
        version_dir = Path(record["version_dir"])
        decision = read_json(version_dir / "decision.json")
        attribution = read_json(version_dir / "batch_attribution.json")
        associations, _ = read_jsonl_records(version_dir / "associations.jsonl")
        causal_chains, _ = read_jsonl_records(version_dir / "causal_chains.jsonl")
        conflicts, _ = read_jsonl_records(version_dir / "attribution_conflicts.jsonl")
        load_errors, _ = read_jsonl_records(version_dir / "load_errors.jsonl")
        return {
            "record": record,
            "version_dir": version_dir,
            "decision": decision,
            "batch_attribution": attribution,
            "associations": [item for _, item in associations],
            "causal_chains": [item for _, item in causal_chains],
            "conflicts": [item for _, item in conflicts],
            "load_errors": [item for _, item in load_errors],
        }

    def load_latest_for_batch(self, batch_id: str, release_id: str) -> dict[str, Any] | None:
        pointer_path = self._batch_root(batch_id, release_id) / "latest.json"
        if not pointer_path.exists():
            return None
        return self.load_bundle(read_json(pointer_path))

    def load_all_latest(self) -> dict[str, list[dict[str, Any]]]:
        decisions: list[dict[str, Any]] = []
        associations: list[dict[str, Any]] = []
        causal_chains: list[dict[str, Any]] = []
        latest_pointers: list[dict[str, Any]] = []
        latest_paths = list(self.service_dir.glob("batches/*/releases/*/latest.json"))
        for pointer_path in sorted(latest_paths):
            pointer = read_json(pointer_path)
            bundle = self.load_bundle(pointer)
            decisions.append(bundle["decision"])
            associations.extend(bundle["associations"])
            causal_chains.extend(bundle["causal_chains"])
            latest_pointers.append(pointer)
        return {
            "decisions": decisions,
            "associations": associations,
            "causal_chains": causal_chains,
            "latest_pointers": latest_pointers,
        }

    def write_consistency_report(self, report: dict[str, Any], *, stamp: str | None = None) -> Path:
        directory = self.service_dir / "consistency"
        directory.mkdir(parents=True, exist_ok=True)
        filename = f"consistency-{stamp or utc_stamp()}.json"
        return write_json(directory / filename, report)
