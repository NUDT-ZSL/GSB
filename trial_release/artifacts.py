from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import write_json, write_jsonl


def write_run_artifacts(out_dir: str | Path, result: dict[str, Any]) -> None:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    write_jsonl(output / "step_outputs.jsonl", result["step_outputs"])
    write_jsonl(output / "gradient_ledger.jsonl", result["gradient_ledger"])
    write_jsonl(output / "optimizer_ledger.jsonl", result["commit_ledger"])
    write_json(output / "weighted_stats.json", result["stats"])
    write_json(output / "run_manifest.json", result["manifest"])
    write_json(output / "runtime.json", result.get("runtime", {}))

    resolved = result.get("resolved")
    if resolved is not None:
        write_jsonl(output / "attribution_table.jsonl", resolved["attribution"])
        write_jsonl(output / "quota_ledger.jsonl", resolved["quota_ledger"])

    summary = {
        "mode": result["mode"],
        "output_dir": str(output),
        "step_output_count": len(result["step_outputs"]),
        "gradient_record_count": len(result["gradient_ledger"]),
        "commit_count": len(result["commit_ledger"]),
        "boundary": result["boundary"],
        "stats": result["stats"],
        "resource_timing": result.get("runtime", {}).get("timing", {}),
        "fault": result.get("fault", {"name": "none"}),
    }
    write_json(output / "summary.json", summary)
