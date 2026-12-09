"""Peak-RSS probe used by the acceptance benchmark.

Run in a fresh process so that the measurement captures the complete
diagnosis-plus-resampling footprint rather than cumulative benchmark state.
"""

from __future__ import annotations

import argparse
import json
import resource

from .kernel import diagnose_payload
from .reference import reference_diagnose
from .simulation import BASELINE_DESIGN, LARGE_DESIGN, generate_case


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--design", choices=["baseline", "three_x"], required=True)
    parser.add_argument("--offset", default="none")
    args = parser.parse_args()
    design = BASELINE_DESIGN if args.design == "baseline" else LARGE_DESIGN
    payload = generate_case(
        design,
        "cross",
        args.offset,
        repeat_index=0,
        include_baseline=(args.offset != "none"),
    )
    result = diagnose_payload(payload)
    reference = reference_diagnose(
        payload["records"],
        payload["config"],
        payload["truth"],
        payload["batch_id"],
    )
    max_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    print(
        json.dumps(
            {
                "design": args.design,
                "max_rss_kib": max_rss,
                "estimate": result.get("estimate"),
                "reference_estimate": reference.get("reference_estimate"),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
