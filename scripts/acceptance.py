#!/usr/bin/env python3
"""End-to-end acceptance for the bone-fragment reassembly kernel.

Runs the full delivered pipeline from the fixed-seed fixtures in a fresh
temporary store:

1. batch_001 full ingest (first run computes everything);
2. batch_002 incremental update with incremental-vs-full consistency check;
3. evaluation against the human-annotated truth (ranking, hard-negative
   rejection, groups/parts, error codes, texture markers, consistency and
   impact localization).

Exit code 0 means every acceptance check passed.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from bone_assembly.config import load_config  # noqa: E402
from bone_assembly.evaluate import evaluate_against_truth  # noqa: E402
from bone_assembly.store import LocalStore  # noqa: E402
from bone_assembly.util import dump_json  # noqa: E402


def main() -> int:
    config_path = REPO_ROOT / "configs" / "default.json"
    truth_path = REPO_ROOT / "data" / "truth" / "ground_truth.json"
    templates_dir = REPO_ROOT / "data" / "templates"
    batch1 = REPO_ROOT / "data" / "batches" / "batch_001"
    batch2 = REPO_ROOT / "data" / "batches" / "batch_002"

    work = Path(tempfile.mkdtemp(prefix="bone_accept_"))
    store_dir = work / "store"
    out_dir = work / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[acceptance] workspace: {work}")
    print("[acceptance] === batch_001 (full ingest) ===")
    from bone_assembly.cli import main as cli_main

    rc1 = cli_main([
        "run", "--fragments-dir", str(batch1), "--config", str(config_path),
        "--store-dir", str(store_dir), "--output-dir", str(out_dir),
        "--templates-dir", str(templates_dir),
    ])
    if rc1 != 0:
        print("[acceptance] batch1 run failed", file=sys.stderr)
        return rc1

    print("[acceptance] === batch_002 (incremental + consistency) ===")
    rc2 = cli_main([
        "run", "--fragments-dir", str(batch2), "--config", str(config_path),
        "--store-dir", str(store_dir), "--output-dir", str(out_dir),
        "--templates-dir", str(templates_dir), "--check-consistency",
    ])
    if rc2 != 0:
        print("[acceptance] batch2 run failed", file=sys.stderr)
        return rc2

    print("[acceptance] === evaluate against human truth ===")
    cfg = load_config(config_path)
    store = LocalStore(store_dir)
    report = evaluate_against_truth(
        store=store, truth_path=truth_path, cfg=cfg,
        templates_dir=str(templates_dir),
        output_path=out_dir / "acceptance_report.json",
        check_consistency=True,
    )

    # Also publish the report into the repository output/ for handover.
    repo_out = REPO_ROOT / "output"
    repo_out.mkdir(exist_ok=True)
    dump_json(repo_out / "acceptance_report_e2e.json", report)

    print("\n[acceptance] ===== SUMMARY =====")
    for check in report["checks"]:
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['check']}")
    print(f"[acceptance] report: {out_dir / 'acceptance_report.json'}")
    print(f"[acceptance] published copy: {repo_out / 'acceptance_report_e2e.json'}")

    if report["acceptance_passed"]:
        print("[acceptance] ALL ACCEPTANCE CHECKS PASSED ✓")
        shutil.rmtree(work, ignore_errors=True)
        return 0
    print("[acceptance] ACCEPTANCE FAILED ✗", file=sys.stderr)
    print(f"[acceptance] workspace retained for inspection: {work}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
