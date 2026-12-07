"""Command-line entry point for offline generation/detection/persistence."""

from __future__ import annotations

import argparse
import json

from .generator import SampleGenerator
from .pipeline import run_pipeline, read_batch, write_csv
from .persistence import connect, list_batches


def cmd_generate(args) -> None:
    sample = SampleGenerator(args.seed).generate()
    write_csv(args.observations, sample["observations"],
              ["station", "direction", "month", "value", "load_order"])
    write_csv(args.caliber, sample["caliber"],
              ["station", "effective_month", "version", "inflow_shift"])
    with open(args.truth, "w", encoding="utf-8") as handle:
        json.dump({
            "seed": sample["seed"],
            "truth_segments": sample["truth_segments"],
            "truth_bursts": sample["truth_bursts"],
        }, handle, ensure_ascii=False, indent=2)
    print(f"generated {len(sample['observations'])} observation rows "
          f"(seed={args.seed}) -> {args.observations}")


def cmd_detect(args) -> None:
    result = run_pipeline(
        seed=args.seed, config_name=args.sensitivity,
        db_path=args.db, batch_id=args.batch_id, out_dir=args.out_dir)
    print(f"batch={result['batch_id']} sensitivity={args.sensitivity}")
    for key, payload in result["per_series"].items():
        cats = [s["category"] for s in payload["segments"]]
        print(f"  {key}: {len(payload['segments'])} segments {cats}")


def cmd_readback(args) -> None:
    current = None
    if args.current_caliber:
        from .pipeline import read_csv
        current = read_csv(args.current_caliber)
    payload = read_batch(args.db, args.batch_id, current, args.station)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_batches(args) -> None:
    conn = connect(args.db)
    try:
        for row in list_batches(conn):
            print(row)
    finally:
        conn.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flow_cpd",
        description="Offline flow change-point detection toolkit")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="generate fixed-seed sample files")
    gen.add_argument("--seed", type=int, default=20240607)
    gen.add_argument("--observations", default="artifacts/observations.csv")
    gen.add_argument("--caliber", default="artifacts/caliber_versions.csv")
    gen.add_argument("--truth", default="artifacts/truth.json")
    gen.set_defaults(func=cmd_generate)

    det = sub.add_parser("detect", help="run full detection pipeline")
    det.add_argument("--seed", type=int, default=20240607)
    det.add_argument("--sensitivity", default="balanced",
                     choices=["high", "balanced", "low"])
    det.add_argument("--db", default="artifacts/flow_cpd.sqlite")
    det.add_argument("--out-dir", default="artifacts")
    det.add_argument("--batch-id", default=None)
    det.set_defaults(func=cmd_detect)

    rb = sub.add_parser("readback", help="read back a persisted batch")
    rb.add_argument("--db", default="artifacts/flow_cpd.sqlite")
    rb.add_argument("--batch-id", required=True)
    rb.add_argument("--station", default=None)
    rb.add_argument("--current-caliber", default=None,
                    help="updated caliber CSV; flags stale conclusions")
    rb.set_defaults(func=cmd_readback)

    ls = sub.add_parser("batches", help="list persisted batches")
    ls.add_argument("--db", default="artifacts/flow_cpd.sqlite")
    ls.set_defaults(func=cmd_batches)
    return parser


def main(argv=None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
