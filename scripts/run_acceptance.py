#!/usr/bin/env python3
"""Generate samples and execute the repository acceptance flow."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from solar_aggregator.generation import generate_all
from solar_aggregator.runner import execute_scenario


def _bytes(path: Path) -> bytes:
    return path.read_bytes()


def main() -> int:
    data_root = REPO_ROOT / "data" / "scenarios"
    run_root = REPO_ROOT / "artifacts" / "acceptance"
    checkpoint_root = REPO_ROOT / "artifacts" / "acceptance-checkpoints"
    if run_root.exists():
        shutil.rmtree(run_root)
    if checkpoint_root.exists():
        shutil.rmtree(checkpoint_root)
    run_root.mkdir(parents=True)
    checkpoint_root.mkdir(parents=True)
    generate_all(data_root, force=True)

    failures: list[str] = []
    for name in ("inspection_burst", "consumer_decline"):
        outcome = execute_scenario(
            data_root / name,
            output_dir=run_root / name,
        )
        assert outcome.oracle_report is not None
        report = outcome.oracle_report
        print(
            f"{name}: oracle_ok={report['ok']} "
            f"adjustments={report['adjustment_comparison']['main_count']} "
            f"drops={sum(d['count'] for d in outcome.result.ledger['drops'])} "
            f"max_waterline={report['capacity_guard']['max_main_waterline']}"
        )
        if not report["ok"]:
            failures.append(f"{name}: oracle mismatch {report['first_mismatch']}")
        if report["capacity_guard"]["violation_count"]:
            failures.append(f"{name}: capacity violation")
        if report["highest_level_guard"]["drop_records"]:
            failures.append(f"{name}: highest-level drop record")

    scenario = data_root / "consumer_decline"
    full_out = run_root / "resume_full"
    interrupted_out = run_root / "resume_interrupted"
    checkpoint = checkpoint_root / "consumer_decline.json"
    full = execute_scenario(scenario, output_dir=full_out)
    interrupted = execute_scenario(
        scenario,
        checkpoint_path=checkpoint,
        checkpoint_every=1,
        stop_at_tick=59,
    )
    if interrupted.result is not None:
        failures.append("interrupt did not stop")
    resumed = execute_scenario(
        scenario,
        output_dir=interrupted_out,
        checkpoint_path=checkpoint,
        checkpoint_every=10,
        resume=True,
    )
    for filename in (
        "ledger.json",
        "tick_curves.json",
        "topic_summary.json",
        "oracle_comparison.json",
        "rejects.jsonl",
        "manifest.json",
    ):
        if _bytes(full_out / filename) != _bytes(interrupted_out / filename):
            failures.append(f"resume mismatch: {filename}")
    print(
        "resume: byte-identical="
        f"{not any(item.startswith('resume mismatch') for item in failures)}"
    )

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print("acceptance: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

