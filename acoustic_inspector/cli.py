"""Command-line entry point for the offline acoustic inspection pipeline."""

import argparse
import json

from .generator import generate_survey
from .pipeline import run_analysis
from .storage import init_db, set_plan_version


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="mixed", choices=["coexist", "boundary", "mixed"])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--room-id", default="room_a")
    parser.add_argument("--batch-id", default="batch_001")
    parser.add_argument("--db", default=None, help="SQLite database path for persistence")
    parser.add_argument("--inject-offset", default=None,
                        help="point_id:dx:dy to inject a ledger position offset")
    args = parser.parse_args(argv)

    inject = None
    if args.inject_offset:
        point_id, dx, dy = args.inject_offset.split(":")
        inject = {"point_id": point_id, "dx": float(dx), "dy": float(dy)}

    survey = generate_survey(
        seed=args.seed,
        room_id=args.room_id,
        batch_id=args.batch_id,
        scenario=args.scenario,
        inject_offset=inject,
    )
    conn = None
    if args.db:
        conn = init_db(args.db)
        set_plan_version(conn, survey["room_id"], survey["plan_version"])
    result = run_analysis(survey, db_conn=conn)

    summary = {
        "registration_stats": result["registration"]["stats"],
        "registration_outliers": result["registration"]["outliers"],
        "regions": [
            {k: r[k] for k in ("region_id", "kind", "box", "peak_band_hz", "strength")}
            for r in result["regions"]
        ],
        "evaluation_counts": result["evaluation"]["counts"],
        "cross_check": {
            "compared": result["reference_cross_check"]["compared"],
            "matched_pairs": result["reference_cross_check"]["matched_pairs"],
        },
        "retest_suggestions": result["retest_suggestions"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
