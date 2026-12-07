"""End-to-end deterministic isolation replay orchestration."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Optional

from .config import ExperimentConfig, load_config
from .loader import (
    load_accounts,
    load_requests,
    load_visibility_matrix,
    load_write_whitelist,
)
from .models import (
    AccountInventory,
    Decision,
    DeliveryRecord,
    LoadError,
    NormalizedRequest,
    TeamReport,
    Violation,
)
from .policy import BoundaryPolicy, collect_violations
from .report import build_report
from .simulator import ShadowChannelSimulator
from .store import EvidenceStore


@dataclass(frozen=True)
class RunResult:
    run_id: str
    run_metadata: Mapping[str, Any]
    config: ExperimentConfig
    inventory: AccountInventory
    requests: tuple[NormalizedRequest, ...]
    load_errors: tuple[LoadError, ...]
    decisions: tuple[Decision, ...]
    violations: tuple[Violation, ...]
    deliveries: tuple[DeliveryRecord, ...]
    team_reports: tuple[TeamReport, ...]
    report: Mapping[str, Any]
    simulator_snapshot: Mapping[str, Any]


def _run_id(config: ExperimentConfig, input_fingerprint: str) -> str:
    digest = hashlib.sha256()
    digest.update(str(config.seed).encode("ascii"))
    digest.update(b"\0")
    digest.update(config.config_hash.encode("ascii"))
    digest.update(b"\0")
    digest.update(input_fingerprint.encode("ascii"))
    return digest.hexdigest()


def run_experiment(
    config_path: str | Path,
    *,
    database_path: Optional[str | Path] = None,
    persist: bool = True,
) -> RunResult:
    config = load_config(config_path)
    if database_path is not None:
        config = replace(config, database_path=Path(database_path))
    if persist:
        EvidenceStore(config.database_path)

    inventory = load_accounts(config.accounts_path)
    visibility_rules = load_visibility_matrix(config.visibility_matrix_path)
    whitelist_rules = load_write_whitelist(config.write_whitelist_path)
    load_result = load_requests(config.request_files, inventory)
    requests = load_result.requests
    load_errors = load_result.errors

    simulator = ShadowChannelSimulator(
        inventory,
        visibility_rules=visibility_rules,
        whitelist_rules=whitelist_rules,
    )
    policy = BoundaryPolicy(
        visibility_rules=visibility_rules,
        whitelist_rules=whitelist_rules,
        channel_by_team=simulator.channel_by_team,
    )
    decisions = tuple(policy.decide(request) for request in requests)
    deliveries = tuple(
        simulator.deliver(request, decision, request.sequence)
        for request, decision in zip(requests, decisions)
    )
    violations = collect_violations(requests, decisions)

    input_fingerprint = config.input_fingerprint()
    run_id = _run_id(config, input_fingerprint)
    report_bundle = build_report(
        inventory=inventory,
        requests=requests,
        errors=load_errors,
        decisions=decisions,
        violations=violations,
        deliveries=deliveries,
        seed=config.seed,
        run_id=run_id,
        simulator_snapshot=simulator.snapshot(),
    )
    result = RunResult(
        run_id=run_id,
        run_metadata={
            "run_id": run_id,
            "seed": config.seed,
            "config_hash": config.config_hash,
            "input_fingerprint": input_fingerprint,
        },
        config=config,
        inventory=inventory,
        requests=requests,
        load_errors=load_errors,
        decisions=decisions,
        violations=violations,
        deliveries=deliveries,
        team_reports=report_bundle.team_reports,
        report=report_bundle.report,
        simulator_snapshot=simulator.snapshot(),
    )

    if persist:
        EvidenceStore(config.database_path).save_run(result)
    return result


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_dump(value) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: list[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(_json_dump(row) + "\n")


def write_artifacts(result: RunResult) -> dict[str, Path]:
    config = result.config
    _write_json(config.report_path, result.report)
    _write_jsonl(
        config.decisions_path,
        [decision.to_dict() for decision in result.decisions],
    )
    _write_jsonl(
        config.violations_path,
        [violation.to_dict() for violation in result.violations],
    )
    _write_jsonl(
        config.deliveries_path,
        [delivery.to_dict() for delivery in result.deliveries],
    )
    return {
        "report": config.report_path,
        "decisions": config.decisions_path,
        "violations": config.violations_path,
        "deliveries": config.deliveries_path,
    }
