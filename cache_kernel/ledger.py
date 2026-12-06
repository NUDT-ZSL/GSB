"""Persistent, deterministic cache and test-skip ledgers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .report import render_review
from .util import read_json, write_json


def _relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def _load_or_init(path: Path, initial: dict[str, Any]) -> dict[str, Any]:
    if path.exists():
        return read_json(path)
    return initial


def _compact_target(target: dict[str, Any], decision_ref: str) -> dict[str, Any]:
    return {
        "target_id": target["target_id"],
        "verdict": target["verdict"],
        "verdict_label": target["verdict_label"],
        "reuse_safe": target["reuse_safe"],
        "trigger_files": target["trigger_files"],
        "primary_path": target["introduction"]["primary_path"]["path"],
        "primary_path_nodes": target["introduction"]["primary_path"]["labels"],
        "path_count": target["introduction"]["path_count"],
        "cache_key": target["cache"]["cache_key"],
        "logical_cache_key": target["cache"]["logical_cache_key"],
        "cache_hit": target["cache"]["cache_hit"],
        "cache_record_id": target["cache"]["cache_record_id"],
        "artifact_id": target["cache"]["artifact_id"],
        "declaration_versions": target["declaration"]["declaration_versions"],
        "conflicts": target["declaration"]["conflicts"],
        "unit_accounts": [
            {
                "unit": unit["unit"],
                "verdict": unit["verdict"],
                "cache_hit": unit["cache_hit"],
                "cache_usable": unit["cache_usable"],
                "cache_key": unit["cache_key"],
                "cache_record_id": unit["cache_record_id"],
                "artifact_id": unit["artifact_id"],
                "reasons": unit["reasons"],
            }
            for unit in target["units"]
        ],
        "reasons": target["reasons"],
        "test_account": target["test_account"],
        "decision_ref": decision_ref,
    }


def save_run(
    report: dict[str, Any],
    runs_root: str | os.PathLike[str] = "runs",
    ledger_root: str | os.PathLike[str] = "ledger",
) -> dict[str, Path]:
    runs_path = Path(runs_root)
    ledger_path = Path(ledger_root)
    run_dir = runs_path / f"seed-{report['seed']}" / report["scenario_id"]
    decision_file = run_dir / "decision.json"
    review_file = run_dir / "review.md"
    write_json(decision_file, report)
    review_file.parent.mkdir(parents=True, exist_ok=True)
    review_file.write_text(render_review(report), encoding="utf-8", newline="\n")
    decision_ref = _relative(decision_file)

    accounts_file = ledger_path / "cache_accounts.json"
    accounts_doc = _load_or_init(
        accounts_file,
        {"schema_version": "cache-ledger/1.0", "runs": {}},
    )
    compact_targets = [_compact_target(target, decision_ref) for target in report["target_decisions"]]
    accounts_doc.setdefault("runs", {})[report["run_key"]] = {
        "run_key": report["run_key"],
        "seed": report["seed"],
        "scenario_id": report["scenario_id"],
        "sequence": report.get("sequence"),
        "scenario_title": report.get("scenario_title"),
        "commit_id": report["commit"].get("commit_id"),
        "input_fingerprint": report["input_fingerprint"],
        "decision_ref": decision_ref,
        "account": report["account"],
        "targets": compact_targets,
    }
    write_json(accounts_file, accounts_doc)

    index_file = ledger_path / "run_index.json"
    run_entries = list(accounts_doc["runs"].values())
    run_entries.sort(
        key=lambda item: (
            int(item.get("seed", 0)),
            item.get("sequence") if item.get("sequence") is not None else 9999,
            str(item.get("scenario_id")),
            str(item.get("run_key")),
        )
    )
    write_json(
        index_file,
        {
            "schema_version": "run-index/1.0",
            "run_count": len(run_entries),
            "runs": [
                {
                    "run_key": item["run_key"],
                    "seed": item["seed"],
                    "scenario_id": item["scenario_id"],
                    "sequence": item.get("sequence"),
                    "commit_id": item.get("commit_id"),
                    "decision_ref": item["decision_ref"],
                    "account": item["account"],
                }
                for item in run_entries
            ],
        },
    )

    target_history_file = ledger_path / "target_history.json"
    target_history = _load_or_init(
        target_history_file, {"schema_version": "target-history/1.0", "targets": {}}
    )
    for target in compact_targets:
        history_key = f"seed-{report['seed']}:{target['target_id']}"
        bucket = target_history["targets"].setdefault(
            history_key,
            {"seed": report["seed"], "target_id": target["target_id"], "occurrences": {}},
        )
        bucket["occurrences"][report["run_key"]] = {
            "run_key": report["run_key"],
            "scenario_id": report["scenario_id"],
            "sequence": report.get("sequence"),
            "commit_id": report["commit"].get("commit_id"),
            "verdict": target["verdict"],
            "verdict_label": target["verdict_label"],
            "cache_record_id": target["cache_record_id"],
            "artifact_id": target["artifact_id"],
            "cache_key": target["cache_key"],
            "trigger_files": target["trigger_files"],
            "primary_path": target["primary_path"],
            "reasons": target["reasons"],
            "test_account": target["test_account"],
            "decision_ref": decision_ref,
        }
        occurrences = list(bucket["occurrences"].values())
        occurrences.sort(
            key=lambda item: (
                item.get("sequence") if item.get("sequence") is not None else 9999,
                str(item["scenario_id"]),
                str(item["run_key"]),
            )
        )
        bucket["history"] = occurrences
    write_json(target_history_file, target_history)

    skip_file = ledger_path / "test_skip_ledger.json"
    skip_doc = _load_or_init(
        skip_file, {"schema_version": "test-skip-ledger/1.0", "entries": {}}
    )
    for test in report["test_selection"]["skipped_tests"]:
        entry_key = f"{report['run_key']}::{test['test_id']}"
        skip_doc.setdefault("entries", {})[entry_key] = {
            "entry_key": entry_key,
            "run_key": report["run_key"],
            "seed": report["seed"],
            "scenario_id": report["scenario_id"],
            "sequence": report.get("sequence"),
            "commit_id": report["commit"].get("commit_id"),
            "test_id": test["test_id"],
            "test_name": test["test_name"],
            "skip_reason": test["skip_reason"],
            "latest_evidence_id": test["latest_evidence_id"],
            "historical_pass_round": test["historical_pass_round"],
            "budget_margin": test["budget_margin"],
            "coverage_guarantees": test["coverage_guarantees"],
            "evidence_chain": test["evidence_chain"],
            "decision_ref": decision_ref,
        }
    write_json(skip_file, skip_doc)

    return {
        "decision": decision_file,
        "review": review_file,
        "accounts": accounts_file,
        "index": index_file,
        "target_history": target_history_file,
        "skip_ledger": skip_file,
    }


def query_target_history(ledger_root: str | os.PathLike[str], seed: int, target_id: str) -> dict[str, Any] | None:
    path = Path(ledger_root) / "target_history.json"
    if not path.exists():
        return None
    doc = read_json(path)
    return doc.get("targets", {}).get(f"seed-{seed}:{target_id}")


def query_skipped_test(ledger_root: str | os.PathLike[str], test_id: str) -> list[dict[str, Any]]:
    path = Path(ledger_root) / "test_skip_ledger.json"
    if not path.exists():
        return []
    doc = read_json(path)
    return [
        entry for entry in doc.get("entries", {}).values()
        if entry.get("test_id") == test_id
    ]
