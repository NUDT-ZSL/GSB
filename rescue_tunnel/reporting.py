"""运行结果 JSON 导出。"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .engine import RunOutput
from .model import DIAGNOSIS_LABELS, EngineeringData
from .storage import audit_accounting, query_accounting


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def export_run_artifacts(
    output_dir: str | Path,
    data: EngineeringData,
    run_output: RunOutput,
    connection,
) -> dict[str, str]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    accounting = query_accounting(connection)
    audit = audit_accounting(connection)
    status_counts = Counter(result.status for result in run_output.results)
    diagnosis_counts = Counter(
        result.diagnosis
        for result in run_output.results
        if result.diagnosis is not None
    )
    load_errors = [error.to_dict() for error in data.load_errors]
    excluded_terminals = [
        {
            "terminal_id": terminal_id,
            "team": data.terminals[terminal_id].team,
            "normalized": data.terminals[terminal_id].normalized.normalized,
            "load_errors": [
                error.to_dict()
                for error in data.load_errors
                if error.terminal_id == terminal_id
            ],
        }
        for terminal_id in sorted(data.excluded_terminals)
        if terminal_id in data.terminals
    ]
    summary = {
        "seed": data.seed,
        "source_path": data.source_path,
        "terminal_count": len(data.terminals),
        "excluded_terminal_count": len(data.excluded_terminals),
        "runtime_request_count": len(run_output.results),
        "load_error_count": len(data.load_errors),
        "status_counts": dict(status_counts),
        "runtime_diagnosis_counts": dict(diagnosis_counts),
        "runtime_diagnosis_labels": {
            key: DIAGNOSIS_LABELS.get(key, key)
            for key in diagnosis_counts
        },
        "conflict_count": len(run_output.conflicts),
        "accounting_audit": audit["status"],
        "accounting_bad_request_ids": audit["bad_request_ids"],
        "note": "装载期 E_LOAD 不计入运行期诊断与失败率。",
    }
    payloads = {
        "summary.json": summary,
        "load_errors.json": load_errors,
        "excluded_terminals.json": excluded_terminals,
        "conflicts.json": run_output.conflicts,
        "requests.json": [
            result.to_dict() for result in run_output.results
        ],
        "accounting.json": accounting,
        "accounting_audit.json": audit,
    }
    for filename, payload in payloads.items():
        _write_json(output_dir / filename, payload)
    return {
        filename: str(output_dir / filename)
        for filename in payloads
    }
