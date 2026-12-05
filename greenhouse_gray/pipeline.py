"""End-to-end deterministic gray routing and mirror verification pipeline."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from .batching import build_mirror_batches, partition_integrity
from .consistency import build_consistency_report
from .diagnostics import build_terminal_diagnostic_view
from .io_utils import load_records, read_json, write_json, write_jsonl, write_text
from .ledger import Ledger
from .mirror import evaluate_mirror
from .report import render_markdown_report
from .routing import route_message
from .timeutils import current_utc_iso
from .validation import (
    validate_batch_config,
    validate_message,
    validate_mirror_config,
    validate_routing_config,
    normalize_target_manifest,
)
from .verification import compare_expected


MESSAGE_FILE_CANDIDATES = (
    "telemetry.jsonl",
    "telemetry.ndjson",
    "telemetry.json",
    "messages.jsonl",
    "messages.json",
)
ROUTING_FILE_CANDIDATES = ("routing_rules.json", "routing_config.json", "routing.json")
MIRROR_FILE_CANDIDATES = ("mirror_rules.json", "mirror_config.json", "mirror.json")
TARGET_FILE_CANDIDATES = ("targets.json", "target_instances.json", "service_targets.json")
BATCH_FILE_CANDIDATES = ("batch_config.json", "batching_config.json", "batch.json")
RECEIPT_FILE_CANDIDATES = (
    "shadow_receipts.jsonl",
    "shadow_receipts.ndjson",
    "shadow_receipts.json",
    "receipts.jsonl",
    "receipts.json",
)


def find_file(input_dir: Path, candidates: tuple[str, ...], required: bool = False) -> Path | None:
    for name in candidates:
        path = input_dir / name
        if path.exists() and path.is_file():
            return path
    if required:
        searched = ", ".join(str(input_dir / name) for name in candidates)
        raise FileNotFoundError(f"未找到必需输入文件，已尝试: {searched}")
    return None


def load_optional_records(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    return load_records(path)


def build_validation_report(
    target_issues: list[dict[str, str]],
    target_manifest: dict[str, dict[str, Any]],
    routing_config: dict[str, Any],
    mirror_config: dict[str, Any],
    batch_config: dict[str, Any],
    diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    error_code_counts: dict[str, int] = {}
    accepted_count = 0
    rejected_count = 0
    for diagnostic in diagnostics:
        if diagnostic["status"] == "accepted":
            accepted_count += 1
        else:
            rejected_count += 1
        for error in diagnostic.get("errors", []):
            code = error["code"]
            error_code_counts[code] = error_code_counts.get(code, 0) + 1

    config_valid = (
        not target_issues
        and routing_config["valid"]
        and mirror_config["valid"]
        and batch_config["valid"]
    )
    return {
        "generated_at": current_utc_iso(),
        "config_valid": config_valid,
        "target_manifest": {
            "target_count": len(target_manifest),
            "errors": target_issues,
            "valid": not target_issues,
        },
        "routing_config": routing_config,
        "mirror_config": mirror_config,
        "batch_config": batch_config,
        "message_validation": {
            "total": len(diagnostics),
            "accepted_count": accepted_count,
            "rejected_count": rejected_count,
            "error_code_counts": error_code_counts,
        },
    }


def _write_artifacts(result: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "validation_report.json", result["validation_report"])
    write_jsonl(output_dir / "message_diagnostics.jsonl", result["diagnostics"])
    write_jsonl(
        output_dir / "routable_messages.jsonl",
        [adjudication["message"] for adjudication in result.get("adjudications", [])],
    )
    write_jsonl(output_dir / "routing_decisions.jsonl", result.get("routing_decisions", []))
    write_jsonl(output_dir / "mirror_decisions.jsonl", result.get("mirror_decisions", []))
    write_json(
        output_dir / "mirror_batches.json",
        {
            "generated_at": result["created_at"],
            "batch_capacity": result["config"]["batch"]["batch_capacity"],
            "partition_integrity": result.get("partition_integrity", {}),
            "batches": result.get("batches", []),
        },
    )
    write_json(output_dir / "consistency_report.json", result.get("consistency", {}))
    write_json(output_dir / "terminal_diagnostic_view.json", result.get("terminal_view", {}))
    if result.get("expected_verification") is not None:
        write_json(output_dir / "expected_verification.json", result["expected_verification"])
    write_json(output_dir / "run_summary.json", result["summary"])
    write_json(output_dir / "ledger_manifest.json", {"ledger_path": result.get("ledger_path")})
    write_text(output_dir / "report.md", render_markdown_report(result))


def run_pipeline(
    input_dir: str | Path,
    output_dir: str | Path | None = None,
    *,
    persist_ledger: bool = True,
    ledger_path: str | Path | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    input_path = Path(input_dir)
    output_path = Path(output_dir) if output_dir is not None else None
    run_id = run_id or f"RUN-{uuid.uuid4().hex[:12]}"
    created_at = current_utc_iso()

    messages_path = find_file(input_path, MESSAGE_FILE_CANDIDATES, required=True)
    routing_path = find_file(input_path, ROUTING_FILE_CANDIDATES, required=True)
    mirror_path = find_file(input_path, MIRROR_FILE_CANDIDATES, required=True)
    targets_path = find_file(input_path, TARGET_FILE_CANDIDATES)
    batch_path = find_file(input_path, BATCH_FILE_CANDIDATES)
    receipts_path = find_file(input_path, RECEIPT_FILE_CANDIDATES)
    expected_path = input_path / "expected.json"
    manifest_path = input_path / "manifest.json"

    messages = load_records(messages_path)
    routing_raw = read_json(routing_path)
    mirror_raw = read_json(mirror_path)
    targets_raw = read_json(targets_path) if targets_path else None
    batch_raw = read_json(batch_path) if batch_path else None
    receipts = load_optional_records(receipts_path)
    expected = read_json(expected_path) if expected_path.exists() else None
    manifest = read_json(manifest_path) if manifest_path.exists() else {}
    seed = manifest.get("seed") if isinstance(manifest, dict) else None

    target_manifest, target_issues = normalize_target_manifest(targets_raw)
    routing_config = validate_routing_config(routing_raw, target_manifest)
    mirror_config = validate_mirror_config(mirror_raw, target_manifest)
    batch_config = validate_batch_config(batch_raw)

    diagnostics: list[dict[str, Any]] = []
    previous_epoch: int | None = None
    seen_message_ids: set[str] = set()
    for source_index, raw_message in enumerate(messages):
        diagnostic, previous_epoch = validate_message(
            raw_message, source_index, previous_epoch, seen_message_ids
        )
        diagnostics.append(diagnostic)

    validation_report = build_validation_report(
        target_issues,
        target_manifest,
        routing_config,
        mirror_config,
        batch_config,
        diagnostics,
    )

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "created_at": created_at,
        "input_dir": str(input_path),
        "output_dir": str(output_path) if output_path else None,
        "seed": seed,
        "status": "config_invalid" if not validation_report["config_valid"] else "completed",
        "validation_report": validation_report,
        "config": {
            "routing": routing_config,
            "mirror": mirror_config,
            "batch": batch_config,
        },
        "diagnostics": diagnostics,
        "routing_decisions": [],
        "mirror_decisions": [],
        "adjudications": [],
        "batches": [],
        "partition_integrity": {},
        "consistency": None,
        "terminal_view": None,
        "expected_verification": None,
        "summary": {},
        "ledger_path": None,
    }

    if not validation_report["config_valid"]:
        base_result["summary"] = {
            "run_id": run_id,
            "status": "config_invalid",
            "message_total": len(diagnostics),
            "validation_passed_count": validation_report["message_validation"]["accepted_count"],
            "validation_rejected_count": validation_report["message_validation"]["rejected_count"],
            "routed_count": 0,
            "mirror_selected_count": 0,
            "batch_count": 0,
            "consistency_all_consistent": False,
            "expected_passed": False,
            "artifact_files": [],
        }
        if output_path is not None:
            _write_artifacts(base_result, output_path)
            ledger_file = Path(ledger_path) if ledger_path else output_path / "ledger.sqlite3"
            if persist_ledger:
                Ledger(ledger_file).save_run(
                    run_id=run_id,
                    created_at=created_at,
                    input_dir=str(input_path),
                    output_dir=str(output_path),
                    seed=seed,
                    validation_report=validation_report,
                    diagnostics=diagnostics,
                    adjudications=[],
                    batches=[],
                    consistency_report=None,
                    terminal_view=None,
                    expected_verification=None,
                    summary=base_result["summary"],
                )
                base_result["ledger_path"] = str(ledger_file)
                write_json(output_path / "ledger_manifest.json", {"ledger_path": str(ledger_file)})
        return base_result

    adjudications: list[dict[str, Any]] = []
    routing_decisions: list[dict[str, Any]] = []
    mirror_decisions: list[dict[str, Any]] = []
    records_by_id: dict[str, dict[str, Any]] = {}
    validation_passed_count = 0

    for diagnostic in diagnostics:
        if diagnostic["status"] != "accepted":
            continue
        validation_passed_count += 1
        message = diagnostic["record"]
        routing = route_message(message, routing_config["rules"])
        routing_decisions.append(routing)
        if routing["status"] != "routed":
            diagnostic["status"] = "rejected"
            diagnostic["stage"] = "routing"
            diagnostic["errors"].append(
                {
                    "code": routing["reject_code"],
                    "severity": "error",
                    "location": f"telemetry[{diagnostic['source_index']}].route",
                    "message": routing["reject_reason"],
                }
            )
            continue

        mirror = evaluate_mirror(message, routing, mirror_config["rules"])
        adjudication = {"message": message, "routing": routing, "mirror": mirror}
        adjudications.append(adjudication)
        mirror_decisions.append(
            {
                "message_id": message["message_id"],
                "terminal_id": message["terminal_id"],
                "firmware_version": message["firmware_version"],
                "config_digest": message["config_digest"],
                "logical_time": message["logical_time"],
                "logical_epoch_ms": message["logical_epoch_ms"],
                **mirror,
            }
        )
        records_by_id[message["message_id"]] = {
            **message,
            "mirror_rule_id": mirror.get("mirror_rule_id"),
        }

    mirror_adjudications = [item for item in adjudications if item["mirror"]["mirror_selected"]]
    batches, _ordered_mirror = build_mirror_batches(
        mirror_adjudications, batch_config["batch_capacity"]
    )
    integrity = partition_integrity(batches)
    consistency = build_consistency_report(batches, records_by_id, receipts)

    expected_verification = None
    if expected is not None:
        expected_verification = compare_expected(
            {"adjudications": adjudications, "batches": batches}, expected
        )

    terminal_view = build_terminal_diagnostic_view(
        adjudications, batches, consistency, expected_verification
    )

    summary = {
        "run_id": run_id,
        "status": "completed",
        "message_total": len(diagnostics),
        "validation_passed_count": validation_passed_count,
        "validation_rejected_count": len(diagnostics) - validation_passed_count,
        "routing_rejected_count": validation_passed_count - len(adjudications),
        "routed_count": len(adjudications),
        "final_rejected_count": len(diagnostics) - len(adjudications),
        "mirror_selected_count": len(mirror_adjudications),
        "mirror_skip_count": len(adjudications) - len(mirror_adjudications),
        "batch_count": len(batches),
        "batch_capacity": batch_config["batch_capacity"],
        "partition_integrity": integrity,
        "consistency_all_consistent": consistency["all_consistent"],
        "consistency_summary": consistency["summary"],
        "expected_passed": expected_verification["passed"] if expected_verification else None,
        "expected_mismatch_count": expected_verification["mismatch_count"] if expected_verification else None,
        "artifact_files": [
            "validation_report.json",
            "message_diagnostics.jsonl",
            "routable_messages.jsonl",
            "routing_decisions.jsonl",
            "mirror_decisions.jsonl",
            "mirror_batches.json",
            "consistency_report.json",
            "terminal_diagnostic_view.json",
            "run_summary.json",
            "report.md",
            "ledger.sqlite3",
        ],
    }

    result = {
        **base_result,
        "status": "completed",
        "routing_decisions": routing_decisions,
        "mirror_decisions": mirror_decisions,
        "adjudications": adjudications,
        "batches": batches,
        "partition_integrity": integrity,
        "consistency": consistency,
        "terminal_view": terminal_view,
        "expected_verification": expected_verification,
        "summary": summary,
    }

    if output_path is not None:
        ledger_file = Path(ledger_path) if ledger_path else output_path / "ledger.sqlite3"
        result["ledger_path"] = str(ledger_file) if persist_ledger else None
        _write_artifacts(result, output_path)
        if persist_ledger:
            Ledger(ledger_file).save_run(
                run_id=run_id,
                created_at=created_at,
                input_dir=str(input_path),
                output_dir=str(output_path),
                seed=seed,
                validation_report=validation_report,
                diagnostics=diagnostics,
                adjudications=adjudications,
                batches=batches,
                consistency_report=consistency,
                terminal_view=terminal_view,
                expected_verification=expected_verification,
                summary=summary,
            )
            write_json(output_path / "ledger_manifest.json", {"ledger_path": str(ledger_file)})
            result["ledger_path"] = str(ledger_file)

    return result
