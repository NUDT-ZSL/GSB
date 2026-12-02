#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from petro_connectivity.config import load_config
from petro_connectivity.generator import generate_sample
from petro_connectivity.pipeline import analyze_sample


SAMPLE_ID = "CARB-001"


def main() -> None:
    config = load_config(ROOT / "configs" / "default_sample.json")
    data_dir = ROOT / "data"
    snapshot_root = ROOT / "snapshots"
    shutil.rmtree(data_dir / SAMPLE_ID, ignore_errors=True)
    shutil.rmtree(snapshot_root / SAMPLE_ID, ignore_errors=True)

    generated = generate_sample(config, data_dir)
    first = analyze_sample(SAMPLE_ID, 3, 1, data_dir, snapshot_root)
    second = analyze_sample(SAMPLE_ID, 5, 2, data_dir, snapshot_root)
    summary = {
        "ok": True,
        "sample_id": SAMPLE_ID,
        "fingerprint": generated.manifest["fingerprint"],
        "rounds": [
            {
                "round": first["round"],
                "se_scale": first["se_scale"],
                "overall_verdict": first["connectivity_report"][
                    "overall_verdict"
                ],
                "topology_diff": first["topology_diff_summary"],
                "breaks": [
                    {
                        "event_id": event["event_id"],
                        "cause": event["attribution"]["code"],
                        "location_xy": event["location_xy"],
                    }
                    for event in first["breaks"]
                ],
                "false_connections": [
                    {
                        "event_id": event["event_id"],
                        "throat_ids": event["throat_ids"],
                        "cause": event["attribution"]["code"],
                        "location_xy": event["location_xy"],
                    }
                    for event in first["false_connections"]
                ],
                "snapshot_dir": first["snapshot_dir"],
            },
            {
                "round": second["round"],
                "se_scale": second["se_scale"],
                "overall_verdict": second["connectivity_report"][
                    "overall_verdict"
                ],
                "topology_diff": second["topology_diff_summary"],
                "changed_connections": second["comparison_to_previous"][
                    "changed_connections"
                ],
                "snapshot_dir": second["snapshot_dir"],
            },
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
