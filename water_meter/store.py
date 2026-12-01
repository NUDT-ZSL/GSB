"""Append-only batch result stubs and per-meter historical lookup."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    E_INVALID_PROBABILITY,
    E_METER_NOT_FOUND,
    E_MISSING_CHARACTER,
    OK,
)
from .gp import validate_probability_vector


def _json_line(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ResultStore:
    def __init__(self, results_dir: str | Path) -> None:
        self.root = Path(results_dir)
        self.batch_root = self.root / "batches"
        self.feature_root = self.root / "features"
        self.store_path = self.root / "store.jsonl"
        self.manifest_path = self.root / "manifest.jsonl"
        self.batch_root.mkdir(parents=True, exist_ok=True)
        self.feature_root.mkdir(parents=True, exist_ok=True)

    def batch_dir(self, batch_id: str) -> Path:
        return self.batch_root / batch_id

    def _read_manifest(self) -> list[dict[str, Any]]:
        if not self.manifest_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.manifest_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
        return entries

    def find_previous_report(
        self,
        current_batch_id: str,
        seed: int,
        analysis_config_id: str | None = None,
    ) -> dict[str, Any] | None:
        for entry in reversed(self._read_manifest()):
            if entry.get("batch_id") == current_batch_id:
                continue
            if int(entry.get("seed", -1)) != int(seed):
                continue
            if (
                analysis_config_id is not None
                and entry.get("analysis_config_id", analysis_config_id)
                != analysis_config_id
            ):
                continue
            report_path = self.batch_root / str(entry["batch_id"]) / "report.json"
            if report_path.exists():
                return json.loads(report_path.read_text(encoding="utf-8"))
        return None

    @staticmethod
    def compare_reports(
        previous: dict[str, Any] | None,
        current: dict[str, Any],
    ) -> dict[str, Any]:
        if previous is None:
            return {
                "status": "no_previous_batch",
                "common_meters": 0,
                "added_meters": [meter["meter_id"] for meter in current["meters"]],
                "changed_scores": {},
                "ranks_changed": {},
            }
        previous_meters = {
            meter["meter_id"]: meter for meter in previous.get("meters", [])
        }
        current_meters = {meter["meter_id"]: meter for meter in current["meters"]}
        common = sorted(set(previous_meters) & set(current_meters))
        added = sorted(set(current_meters) - set(previous_meters))
        changed_scores: dict[str, dict[str, Any]] = {}
        ranks_changed: dict[str, dict[str, Any]] = {}
        for meter_id in common:
            old = previous_meters[meter_id]
            new = current_meters[meter_id]
            old_scores = {
                "status": old.get("status"),
                "anomaly_score": old.get("anomaly_score"),
                "credibility": old.get("meter_credibility"),
                "outside_ratio": old.get("usage", {})
                .get("interval_diagnostics", {})
                .get("outside_ratio"),
                "reading_expected": old.get("readout", {}).get("expected"),
                "reading_interval": [
                    old.get("readout", {}).get("interval_lower"),
                    old.get("readout", {}).get("interval_upper"),
                ],
            }
            new_scores = {
                "status": new.get("status"),
                "anomaly_score": new.get("anomaly_score"),
                "credibility": new.get("meter_credibility"),
                "outside_ratio": new.get("usage", {})
                .get("interval_diagnostics", {})
                .get("outside_ratio"),
                "reading_expected": new.get("readout", {}).get("expected"),
                "reading_interval": [
                    new.get("readout", {}).get("interval_lower"),
                    new.get("readout", {}).get("interval_upper"),
                ],
            }
            if old_scores != new_scores:
                changed_scores[meter_id] = {
                    "previous": old_scores,
                    "current": new_scores,
                }
            if old.get("review_rank") != new.get("review_rank"):
                ranks_changed[meter_id] = {
                    "previous": old.get("review_rank"),
                    "current": new.get("review_rank"),
                }
        return {
            "status": "compared",
            "common_meters": len(common),
            "added_meters": added,
            "removed_meters": sorted(set(previous_meters) - set(current_meters)),
            "changed_scores": changed_scores,
            "ranks_changed": ranks_changed,
            "existing_scores_unchanged": not changed_scores,
        }

    def save_batch(
        self,
        report: dict[str, Any],
        *,
        comparison: dict[str, Any],
    ) -> dict[str, Path]:
        batch_id = str(report["batch_id"])
        output = self.batch_dir(batch_id)
        output.mkdir(parents=True, exist_ok=True)
        report_path = output / "report.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )

        self._write_review_queue(output / "review_queue.csv", report)
        self._write_character_probabilities(
            output / "character_probabilities.csv", report
        )

        existing_manifest = self._read_manifest()
        run_index = len(existing_manifest) + 1
        manifest_entry = {
            "run_index": run_index,
            "batch_id": batch_id,
            "dataset_id": report["dataset_id"],
            "seed": report["config"]["seed"],
            "analysis_config_id": report.get("analysis_config_id"),
            "meter_count": len(report["meters"]),
            "review_count": len(report["review_queue"]),
            "comparison": comparison,
        }
        with self.manifest_path.open("a", encoding="utf-8") as handle:
            handle.write(_json_line(manifest_entry) + "\n")

        with self.store_path.open("a", encoding="utf-8") as handle:
            for meter in report["meters"]:
                handle.write(_json_line(self._stub_record(report, run_index, meter)) + "\n")
            for error in report["errors"]:
                record = {
                    "run_index": run_index,
                    "batch_id": batch_id,
                    "dataset_id": report["dataset_id"],
                    "meter_id": error["meter_id"],
                    "error_code": error["error_code"],
                    "message": error["message"],
                    "valid": False,
                }
                handle.write(_json_line(record) + "\n")
        return {
            "batch_dir": output,
            "report": report_path,
            "store": self.store_path,
            "manifest": self.manifest_path,
        }

    @staticmethod
    def _stub_record(
        report: dict[str, Any], run_index: int, meter: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "run_index": run_index,
            "batch_id": report["batch_id"],
            "dataset_id": report["dataset_id"],
            "meter_id": meter["meter_id"],
            "review_rank": meter["review_rank"],
            "status": meter["status"],
            "status_label": meter["status_label"],
            "error_code": OK,
            "valid": True,
            "reading": {
                "expected": meter["readout"]["expected"],
                "interval_lower": meter["readout"]["interval_lower"],
                "interval_upper": meter["readout"]["interval_upper"],
                "mode": meter["readout"]["mode"],
            },
            "meter_credibility": meter["meter_credibility"],
            "anomaly_score": meter["anomaly_score"],
            "outside_ratio": meter["usage"]["interval_diagnostics"]["outside_ratio"],
            "characters": [
                {
                    "position": item["position"],
                    "probabilities": item["probabilities"],
                    "predicted_class": item["predicted_class"],
                    "low_confidence": item["low_confidence"],
                }
                for item in meter["characters"]
            ],
        }

    @staticmethod
    def _write_review_queue(path: Path, report: dict[str, Any]) -> None:
        fields = [
            "review_rank",
            "meter_id",
            "model",
            "installation_location",
            "status",
            "status_label",
            "anomaly_score",
            "meter_credibility",
            "outside_ratio",
            "review_priority",
            "main_trigger",
        ]
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for item in report["review_queue"]:
                writer.writerow({field: item.get(field, "") for field in fields})

    @staticmethod
    def _write_character_probabilities(path: Path, report: dict[str, Any]) -> None:
        digits = [str(value) for value in range(10)]
        fields = [
            "meter_id",
            "position",
            "predicted_class",
            "max_probability",
            "entropy",
            "credible_lower",
            "credible_upper",
            "credible_mass",
            "low_confidence",
        ] + [f"p_{digit}" for digit in digits]
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for meter in report["meters"]:
                for item in meter["characters"]:
                    row = {
                        "meter_id": meter["meter_id"],
                        "position": item["position"],
                        "predicted_class": item["predicted_class"],
                        "max_probability": item["max_probability"],
                        "entropy": item["entropy"],
                        "credible_lower": item["credible_interval"]["lower"],
                        "credible_upper": item["credible_interval"]["upper"],
                        "credible_mass": item["credible_interval"]["mass"],
                        "low_confidence": item["low_confidence"],
                    }
                    row.update(
                        {
                            f"p_{digit}": item["probabilities"][digit]
                            for digit in digits
                        }
                    )
                    writer.writerow(row)

    def history(self, meter_id: str) -> dict[str, Any]:
        if not self.store_path.exists():
            return {
                "meter_id": meter_id,
                "error_code": E_METER_NOT_FOUND,
                "records": [],
            }
        records: list[dict[str, Any]] = []
        for line in self.store_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("meter_id") != meter_id:
                continue
            if not record.get("valid", False):
                records.append(record)
                continue
            invalid_character: str | None = None
            invalid_code = E_INVALID_PROBABILITY
            characters = record.get("characters")
            if not isinstance(characters, list) or not characters:
                invalid_character = "stored character probability list is missing"
                invalid_code = E_MISSING_CHARACTER
                characters = []
            for character in characters:
                probabilities = [
                    character.get("probabilities", {}).get(str(digit), np.nan)
                    for digit in range(10)
                ]
                valid, reason = validate_probability_vector(probabilities)
                if not valid:
                    invalid_character = reason
                    break
            if invalid_character is not None:
                records.append(
                    {
                        "run_index": record.get("run_index"),
                        "batch_id": record.get("batch_id"),
                        "dataset_id": record.get("dataset_id"),
                        "meter_id": meter_id,
                        "error_code": invalid_code,
                        "message": invalid_character,
                        "valid": False,
                    }
                )
            else:
                records.append(record)
        if not records:
            error_code = E_METER_NOT_FOUND
        elif any(record.get("valid", False) for record in records):
            error_code = OK
        else:
            error_code = str(records[0].get("error_code", E_INVALID_PROBABILITY))
        return {
            "meter_id": meter_id,
            "error_code": error_code,
            "records": records,
        }
