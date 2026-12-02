"""Command-line entry points for sample generation and inspection."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from .generate_sample import generate_dataset
from .pipeline import run_inspection


def _cmd_generate(args: argparse.Namespace) -> int:
    summary = generate_dataset(args.out, args.seed)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    summary = run_inspection(args.data, args.out, args.thresholds,
                             not args.skip_selfcheck)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary.get("status") == "rejected":
        return 2
    if summary.get("acceptance_status") == "fail":
        return 3
    return 0


def _manifest(out_dir: Path) -> dict[str, str]:
    import hashlib

    result: dict[str, str] = {}
    for path in sorted(out_dir.iterdir()):
        if path.is_file():
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            result[path.name] = h.hexdigest()
    return result


def _cmd_verify(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="lining_verify_") as tmp:
        tmp_path = Path(tmp)
        a = tmp_path / "run_a"
        b = tmp_path / "run_b"
        run_inspection(args.data, a, args.thresholds, True)
        run_inspection(args.data, b, args.thresholds, True)
        ma, mb = _manifest(a), _manifest(b)
        same = ma == mb
        report = {
            "status": "pass" if same else "fail",
            "repeat_runs": 2,
            "files_compared": sorted(ma.keys()),
            "mismatched_files": [k for k in ma if ma.get(k) != mb.get(k)],
            "manifest_sha256": {k: ma[k] for k in sorted(ma)},
        }
        if args.out_manifest:
            Path(args.out_manifest).write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if same else 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tunnel-qc", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="generate the fixed-seed sample dataset")
    p.add_argument("--out", default="data")
    p.add_argument("--seed", type=int, default=20261203)
    p.set_defaults(func=_cmd_generate)

    p = sub.add_parser("inspect", help="validate inputs and run the quality inspection")
    p.add_argument("--data", default="data")
    p.add_argument("--out", default="outputs")
    p.add_argument("--thresholds", default="config/thresholds.json")
    p.add_argument("--skip-selfcheck", action="store_true")
    p.set_defaults(func=_cmd_inspect)

    p = sub.add_parser("verify", help="run the pipeline twice and compare all output hashes")
    p.add_argument("--data", default="data")
    p.add_argument("--thresholds", default="config/thresholds.json")
    p.add_argument("--out-manifest", default="")
    p.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
