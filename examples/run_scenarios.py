#!/usr/bin/env python3
"""Create deterministic normal, truncated, tampered, and recovered scenarios."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit_kernel.engine import append_events, recover, verify

NORMAL_INPUT = ROOT / "samples" / "normal_events.json"


def _read_log(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def _write_log(path: Path, records: list[dict]) -> None:
    path.write_text(
        "\n".join(
            json.dumps(
                record,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            for record in records
        )
        + "\n",
        encoding="utf-8",
    )


def _copy_baseline(source: Path, target: Path) -> tuple[Path, Path]:
    target.mkdir(parents=True, exist_ok=True)
    db = target / "audit.db"
    log = target / "audit.jsonl"
    shutil.copy2(source / "audit.db", db)
    shutil.copy2(source / "audit.jsonl", log)
    return db, log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=str(ROOT / "artifacts" / "scenarios"),
        help="scenario output directory (default: artifacts/scenarios)",
    )
    args = parser.parse_args(argv)

    output = Path(args.output).resolve()
    if output.exists():
        shutil.rmtree(output)
    normal_dir = output / "normal"
    normal_dir.mkdir(parents=True)

    append_events(
        normal_dir / "audit.db",
        normal_dir / "audit.jsonl",
        NORMAL_INPUT,
        cli_batch_size=3,
    )
    normal_report = verify(
        normal_dir / "audit.db",
        normal_dir / "audit.jsonl",
        normal_dir / "report.json",
    )

    truncated_db, truncated_log = _copy_baseline(normal_dir, output / "truncated")
    lines = truncated_log.read_bytes().splitlines(keepends=True)
    truncated_log.write_bytes(b"".join(lines[:4]))
    truncated_report = verify(
        truncated_db,
        truncated_log,
        output / "truncated" / "report.json",
    )
    recover(
        truncated_db,
        truncated_log,
        output / "truncated" / "recovery.json",
    )
    truncated_after = verify(
        truncated_db,
        truncated_log,
        output / "truncated" / "after-recovery.json",
    )

    tampered_db, tampered_log = _copy_baseline(normal_dir, output / "tampered")
    records = _read_log(tampered_log)
    records[1]["event_type"] = "ARCHIVED-BY-ATTACKER"
    _write_log(tampered_log, records)
    tampered_report = verify(
        tampered_db,
        tampered_log,
        output / "tampered" / "report.json",
    )
    recovery_report = recover(
        tampered_db,
        tampered_log,
        output / "tampered" / "recovery.json",
    )
    tampered_after = verify(
        tampered_db,
        tampered_log,
        output / "tampered" / "after-recovery.json",
    )

    summary = {
        "normal": normal_report["final_conclusion"],
        "truncated": truncated_report["final_conclusion"],
        "truncated_after_recovery": truncated_after["final_conclusion"],
        "tampered": tampered_report["final_conclusion"],
        "tampered_after_recovery": tampered_after["final_conclusion"],
        "recovery_before_head": recovery_report["chain_head_before_recovery"],
        "recovery_after_head": recovery_report["chain_head_after_recovery"],
    }
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
