"""Command line interface for the legal-aid recording review toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .report import query_report, write_report_artifacts
from .sample_builder import default_config, generate_batch, load_config, write_config_template
from .validate import BatchValidationError


def _cmd_generate(args: argparse.Namespace) -> int:
    if args.config:
        config = load_config(args.config)
    else:
        config = default_config()
        if args.write_config:
            write_config_template(args.write_config)
            print(f"declared config written to {args.write_config}")
    out = Path(args.out)
    generate_batch(config, out)
    print(f"batch {config['batch_id']} generated at {out} "
          f"({len(config['recordings'])} recordings, seed={config['seed']})")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from .pipeline import run_pipeline
    try:
        result = run_pipeline(args.batch)
    except BatchValidationError as exc:
        print("BATCH REJECTED — validation issues:", file=sys.stderr)
        for issue in exc.issues:
            loc = []
            if issue.recording_id:
                loc.append(f"recording={issue.recording_id}")
            if issue.candidate_id:
                loc.append(f"candidate={issue.candidate_id}")
            if issue.path:
                loc.append(f"path={issue.path}")
            print(f"  [{issue.code}] {issue.message} ({', '.join(loc)})", file=sys.stderr)
        if args.out:
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            (out / "validation_rejection.json").write_text(
                json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return 3

    out_dir = Path(args.out) if args.out else Path(args.batch) / "report"
    paths = write_report_artifacts(result.report, out_dir)
    summary = result.report["summary"]
    print(f"report written to {out_dir}")
    for path in paths:
        print(f"  - {path}")
    print("summary:", json.dumps(summary, ensure_ascii=False))
    if result.report["alignment_errors"] and args.strict:
        return 4
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    output = query_report(report, review_only=args.review_only, speaker=args.speaker,
                          channel=args.channel, scope=args.scope,
                          output_format=args.format)
    print(output)
    return 0


def _cmd_accept(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance
    return run_acceptance(batch_dir=args.batch, work_dir=args.work_dir,
                         keep_fixtures=args.keep_fixtures)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lar", description="Offline legal-aid consultation voiceprint & phoneme review")
    parser.add_argument("--version", action="version", version=f"legal-aid-review {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="generate the fixed multi-channel batch")
    p_gen.add_argument("--config", help="declared batch config JSON (default: built-in canonical)")
    p_gen.add_argument("--out", required=True, help="output batch directory")
    p_gen.add_argument("--write-config", help="also write the effective config to this path")
    p_gen.set_defaults(func=_cmd_generate)

    p_run = sub.add_parser("run", help="validate batch and run the full verification pipeline")
    p_run.add_argument("--batch", required=True, help="batch directory containing batch_manifest.json")
    p_run.add_argument("--out", help="report output directory (default: <batch>/report)")
    p_run.add_argument("--strict", action="store_true",
                       help="exit non-zero if any recording alignment fails")
    p_run.set_defaults(func=_cmd_run)

    p_q = sub.add_parser("query", help="filter a generated report")
    p_q.add_argument("--report", required=True, help="path to report.json")
    p_q.add_argument("--review-only", action="store_true", help="only manual-review entries")
    p_q.add_argument("--speaker", help="filter by consultant id (e.g. C02)")
    p_q.add_argument("--channel", help="filter by channel id (e.g. phone_narrowband)")
    p_q.add_argument("--scope", choices=["recording", "pair"], default="recording")
    p_q.add_argument("--format", choices=["markdown", "json", "csv"], default="markdown")
    p_q.set_defaults(func=_cmd_query)

    p_acc = sub.add_parser("accept", help="run acceptance checks against embedded labels")
    p_acc.add_argument("--batch", help="canonical batch directory (default: <project>/data/batch_v1)")
    p_acc.add_argument("--work-dir", help="directory for regenerated/fixture batches")
    p_acc.add_argument("--keep-fixtures", action="store_true")
    p_acc.set_defaults(func=_cmd_accept)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
