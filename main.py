"""Offline relief inspection kernel CLI (generate / run / verify / repro / query)."""

import argparse
import json
import sys

from relief_inspection.common import VersionError, to_native
from relief_inspection.generator import generate_dataset
from relief_inspection.pipeline import run_batch
from relief_inspection.repro import run_repro
from relief_inspection.storage import query
from relief_inspection.verify import verify_batch


def cmd_generate(args):
    path = generate_dataset(args.out, args.seed)
    print(f"dataset generated: {path}")
    return 0


def cmd_run(args):
    results = run_batch(args.data, args.batch, args.store, args.artwork)
    for record, path in results:
        if record["status"] == "ok":
            scale = record["scale"]
            print(
                f"{record['photo_id']}: scale={scale['factor']:.6f} "
                f"sigma={scale['sigma']:.2e} cond_geom={scale['cond_reference_geometry']:.2e} "
                f"flagged_pairs={scale['flagged_pairs']} usable={record['usable_for_repair']}"
            )
            for region in record["regions"]:
                if region["exceeded"]:
                    print(
                        f"  {region['kind']} {region['region_id']}: "
                        f"thickness={region['thickness_m'] * 1000:.2f}mm area={region['area_m2'] * 1e4:.1f}cm2"
                    )
        else:
            print(f"{record['photo_id']}: REJECTED {record['errors']}")
        print(f"  record: {path}")
    return 0


def cmd_verify(args):
    ok, lines = verify_batch(args.data, args.batch, args.store, args.artwork)
    for line in lines:
        print(line)
    return 0 if ok else 1


def cmd_repro(args):
    ok, lines = run_repro(args.data, args.batch, args.artwork)
    for line in lines:
        print(line)
    return 0 if ok else 1


def cmd_query(args):
    try:
        rows = query(args.store, args.artwork, args.batch, args.keypoint)
    except VersionError as err:
        print(f"{err.code}: {err.reason}")
        return 1
    print(json.dumps(to_native(rows), indent=2, sort_keys=True))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="generate fixed-seed dataset")
    p.add_argument("--seed", type=int, default=20261207)
    p.add_argument("--out", default="data")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("run", help="run inspection pipeline for a batch")
    p.add_argument("--data", default="data")
    p.add_argument("--batch", default="batch_001")
    p.add_argument("--store", default="store")
    p.add_argument("--artwork", default=None)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("verify", help="acceptance check against embedded truth")
    p.add_argument("--data", default="data")
    p.add_argument("--batch", default="batch_001")
    p.add_argument("--store", default="store")
    p.add_argument("--artwork", default=None)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("repro", help="determinism / shuffle / outlier reproduction checks")
    p.add_argument("--data", default="data")
    p.add_argument("--batch", default="batch_001")
    p.add_argument("--artwork", default=None)
    p.set_defaults(func=cmd_repro)

    p = sub.add_parser("query", help="query persisted measurement history")
    p.add_argument("--store", default="store")
    p.add_argument("--artwork", default=None)
    p.add_argument("--batch", default=None)
    p.add_argument("--keypoint", default=None)
    p.set_defaults(func=cmd_query)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
