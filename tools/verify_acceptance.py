#!/usr/bin/env python3
"""Independent acceptance checker for generated coordination results."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from content_distribution.engine import Coordinator, PairState, compare_state_maps
from content_distribution.models import load_dataset
from content_distribution.snapshots import SnapshotStore


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/sample"))
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/run"))
    parser.add_argument(
        "--snapshot-dir", type=Path, default=Path("artifacts/snapshots")
    )
    args = parser.parse_args(argv)

    dataset = load_dataset(args.data_dir)
    if dataset.errors:
        print(f"FAIL input has {len(dataset.errors)} validation errors", file=sys.stderr)
        return 2

    output = args.output_dir
    final_states_doc = _load(output / "final_states.json")
    emitted_states = {
        row["pair_key"]: {
            key: value
            for key, value in row.items()
            if key
            not in {
                "state_label",
                "initial_target",
                "ignored_event_count",
                "transition_count",
            }
        }
        for row in final_states_doc["states"]
    }
    fresh_full = Coordinator(dataset, mode="full").run()
    differences, first = compare_state_maps(
        emitted_states, fresh_full.state_map()
    )

    responses = dataset.responses
    unique_keys = {(row.request_id, row.kind) for row in responses}
    duplicate_count = len(responses) - len(unique_keys)
    idempotency = _load(output / "idempotency_report.json")
    retry = _load(output / "retry_limit_compliance.json")
    coverage = _load(output / "coverage_check.json")
    reconciliation = _load(output / "channel_reconciliation.json")
    acceptance = _load(output / "acceptance.json")

    store = SnapshotStore(args.snapshot_dir)
    latest_body, _ = store.load_latest()
    latest_states = {
        key: PairState.from_dict(value).signature()
        for key, value in latest_body.get("pairs", {}).items()
    }
    snapshot_differences, _ = compare_state_maps(
        emitted_states, latest_states
    )

    checks = {
        "fresh_full_replay_matches_emitted_final_states": not differences,
        "duplicate_count_recomputed": (
            idempotency["duplicate_receipt_count"] == duplicate_count
        ),
        "retry_limits_compliant": retry["all_compliant"],
        "published_sets_contained": coverage["all_published_contained_in_target"],
        "channel_accounts_conserved": reconciliation["checks"]["valid"],
        "latest_snapshot_matches_final": not snapshot_differences,
        "published_report_acceptance": acceptance["overall_passed"],
    }
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'} {name}")
    if differences:
        print(json.dumps(first, ensure_ascii=False, indent=2), file=sys.stderr)
    if snapshot_differences:
        print(
            json.dumps(snapshot_differences[0], ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
    return 0 if all(checks.values()) else 5


if __name__ == "__main__":
    raise SystemExit(main())
