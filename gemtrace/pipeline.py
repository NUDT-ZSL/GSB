"""High-level orchestration: replay two complete deterministic runs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .reports import dump_json, hash_report_tree
from .trace import run_evaluation


def run_replay(data_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    out_dir = Path(out_dir)
    a_dir = out_dir / "replay_a"
    b_dir = out_dir / "replay_b"
    run_evaluation(data_dir, a_dir, with_views=True)
    run_evaluation(data_dir, b_dir, with_views=True)
    ha = hash_report_tree(a_dir / "reports")
    hb = hash_report_tree(b_dir / "reports")
    all_files = sorted(set(ha) | set(hb))
    files = {rel: {"a": ha.get(rel), "b": hb.get(rel),
                   "identical": ha.get(rel) == hb.get(rel)} for rel in all_files}
    mismatches = [rel for rel, rec in files.items() if not rec["identical"]]
    report = {
        "schema": "gemtrace.replay/v1",
        "run_a": "replay_a", "run_b": "replay_b",
        "compared_report_files": len(all_files),
        "byte_identical": not mismatches,
        "mismatches": mismatches,
        "files": files,
        "note": "SHA-256 of every file under each run's reports/ tree; "
                "all stochastic sampling uses the fixed-seed SplitMix64 source.",
    }
    dump_json(out_dir / "replay_check.json", report)
    return report
