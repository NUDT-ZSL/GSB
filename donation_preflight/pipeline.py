"""End-to-end deterministic preflight pipeline."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .constants import (
    CATEGORY_ORDER,
    GENERATOR_VERSION,
    SCHEMA_VERSION,
    TOOL_NAME,
    TOOL_VERSION,
)
from .engine import build_report, simulate_selected_requests
from .incremental import run_incremental_comparison
from .model import build_model


def canonical_json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _strategy_name(strategy: dict[str, Any] | None, fallback: str) -> str:
    if isinstance(strategy, dict):
        name = strategy.get("name")
        if isinstance(name, str) and name:
            return name
    return fallback


def run_pipeline(
    sample_document: dict[str, Any],
    baseline_strategy: dict[str, Any] | None = None,
    adjusted_strategy: dict[str, Any] | None = None,
    *,
    input_sha256: dict[str, str] | None = None,
    input_files: dict[str, str] | None = None,
) -> dict[str, Any]:
    baseline_name = _strategy_name(baseline_strategy, "baseline")
    adjusted_name = _strategy_name(adjusted_strategy, "adjusted")
    baseline_model = build_model(
        sample_document, baseline_strategy, strategy_name=baseline_name
    )
    baseline_results = simulate_selected_requests(baseline_model)
    baseline_report = build_report(baseline_model, baseline_results)

    adjusted_model = build_model(
        baseline_model.raw_document,
        adjusted_strategy,
        strategy_name=adjusted_name,
    )
    incremental = run_incremental_comparison(
        baseline_model, adjusted_model, baseline_report
    )
    adjusted_full_report = incremental.pop("adjusted_full_report")

    metadata = sample_document.get("metadata", {})
    seed = metadata.get("seed", 0) if isinstance(metadata, dict) else 0
    if isinstance(seed, bool) or not isinstance(seed, int):
        seed = 0
    hashes = input_sha256 or {
        "sample": canonical_hash(sample_document),
        "baseline_strategy": canonical_hash(baseline_strategy or {}),
        "adjusted_strategy": canonical_hash(adjusted_strategy or {}),
    }
    files = input_files or {
        "sample": "samples.json",
        "baseline_strategy": "strategy_baseline.json",
        "adjusted_strategy": "strategy_adjusted.json",
    }
    baseline_summary = baseline_report["summary"]
    adjusted_summary = adjusted_full_report["summary"]
    result = {
        "schema_version": SCHEMA_VERSION,
        "tool": {
            "name": TOOL_NAME,
            "version": TOOL_VERSION,
            "generator_version": GENERATOR_VERSION,
        },
        "input": {
            "seed": seed,
            "files": files,
            "sha256": hashes,
            "counts": {
                "channels": len(baseline_model.channels),
                "clients": len(baseline_model.clients),
                "upstream_instances": len(baseline_model.instances),
                "requests": len(baseline_model.requests),
                "events": len(baseline_model.events),
            },
            "baseline_strategy": baseline_strategy or {},
            "adjusted_strategy": adjusted_strategy or {},
        },
        "baseline_report": baseline_report,
        "adjusted_full_report": adjusted_full_report,
        "incremental_comparison": incremental,
        "run_summary": {
            "seed": seed,
            "request_count": len(baseline_model.requests),
            "baseline_category_counts": {
                category: baseline_summary["category_counts"][category]
                for category in CATEGORY_ORDER
            },
            "adjusted_category_counts": {
                category: adjusted_summary["category_counts"][category]
                for category in CATEGORY_ORDER
            },
            "baseline_config_error_count": baseline_summary["config_error_count"],
            "adjusted_config_error_count": adjusted_summary["config_error_count"],
            "baseline_ledger_conserved": baseline_summary[
                "ledger_reconciliation"
            ]["conserved"],
            "adjusted_ledger_conserved": adjusted_summary[
                "ledger_reconciliation"
            ]["conserved"],
            "changed_policy_selector_count": len(
                incremental["changed_policy_selectors"]
            ),
            "affected_request_count": incremental["affected_request_count"],
            "incremental_recomputed_count": incremental[
                "recomputed_request_count"
            ],
            "full_recomputed_count": incremental["full_recomputed_count"],
            "incremental_difference_count": len(incremental["differences"]),
            "incremental_consistent": incremental["consistent"],
        },
    }
    return result


def run_from_files(
    sample_path: Path,
    baseline_strategy_path: Path,
    adjusted_strategy_path: Path,
) -> dict[str, Any]:
    sample = load_json(sample_path)
    baseline_strategy = load_json(baseline_strategy_path)
    adjusted_strategy = load_json(adjusted_strategy_path)
    return run_pipeline(
        sample,
        baseline_strategy,
        adjusted_strategy,
        input_sha256={
            "sample": hashlib.sha256(sample_path.read_bytes()).hexdigest(),
            "baseline_strategy": hashlib.sha256(
                baseline_strategy_path.read_bytes()
            ).hexdigest(),
            "adjusted_strategy": hashlib.sha256(
                adjusted_strategy_path.read_bytes()
            ).hexdigest(),
        },
        input_files={
            "sample": sample_path.name,
            "baseline_strategy": baseline_strategy_path.name,
            "adjusted_strategy": adjusted_strategy_path.name,
        },
    )
