"""Command line entry point: generate / validate / run / merge / compare."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .errors import SkillRecError
from .graph_io import dump_json, load_graph
from .generator import generate_graph
from .pipeline import compare_bundles, merge_bundles, run_pipeline, write_bundle
from .validate import validate_graph


def _split_ids(value: str | None) -> list[str] | None:
    if value is None or not value.strip():
        return None
    return [part.strip() for part in value.split(",") if part.strip()]


def _load_id_file(path: str | None) -> list[str] | None:
    if path is None:
        return None
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read().strip()
    if path.endswith(".json"):
        data = json.loads(text)
        if isinstance(data, dict) and "targets" in data:
            data = data["targets"]
        return [str(item) for item in data]
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _cmd_generate(args: argparse.Namespace) -> int:
    graph = generate_graph(
        seed=args.seed,
        n_jobs=args.jobs,
        n_skills=args.skills,
        n_resumes=args.resumes,
        block_dim=args.block_dim,
    )
    dump_json(args.out, graph)
    print(f"generated {args.out}: nodes={len(graph['nodes'])} edges={len(graph['edges'])} seed={args.seed}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    graph = load_graph(args.graph)
    report = validate_graph(graph)
    report_dict = report.to_dict()
    if args.report:
        dump_json(args.report, report_dict)
    print(json.dumps({"ok": report.ok, "error_count": len(report.errors),
                      "warning_count": len(report.warnings), "stats": report.stats},
                     ensure_ascii=False, indent=2))
    if not report.ok:
        print(json.dumps(report.errors, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    graph = load_graph(args.graph)
    config = args.config if args.config else None
    target_ids = _load_id_file(args.targets_file) or _split_ids(args.targets)
    candidate_ids = _split_ids(args.candidates)
    shard = None
    if args.shard_index is not None:
        shard = (args.shard_index, args.shard_count or 1)

    report = validate_graph(graph)
    validation_dict = report.to_dict()
    if not report.ok:
        if args.out:
            dump_json(f"{args.out}/validation_report.json", validation_dict)
        print(json.dumps(report.errors, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    bundle = run_pipeline(
        graph,
        config=config,
        target_ids=target_ids,
        candidate_ids=candidate_ids,
        shard=shard,
    )
    write_bundle(args.out, bundle, validation_report=validation_dict)
    coverage = bundle["coverage"]
    print(
        f"run complete: out={args.out} targets={bundle['manifest']['targets']} "
        f"candidates={bundle['manifest']['candidates']} markers={bundle['manifest']['marker_total']} "
        f"gap_slots={coverage['gap_total_slots']}"
    )
    print(f"marker counts: {json.dumps(coverage['marker_counts'], ensure_ascii=False, sort_keys=True)}")
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    bundles = []
    for input_path in args.inputs:
        from .graph_io import load_bundle

        bundles.append(load_bundle(input_path))
    merged = merge_bundles(bundles)
    write_bundle(args.out, merged)
    print(f"merged {len(bundles)} shard bundles -> {args.out} targets={merged['manifest']['targets']}")
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    diffs = compare_bundles(args.a, args.b)
    if diffs:
        print("INCONSISTENT:")
        for diff in diffs:
            print(f"  - {diff}")
        return 1
    print(f"CONSISTENT: {args.a} == {args.b} (results, coverage, target/candidate order)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m skillrec.cli",
        description="Degree-bucketed neighbour sampling and explainable skill-adjacent job recommendation",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate", help="generate a fixed-seed graph locally")
    p_gen.add_argument("--out", required=True)
    p_gen.add_argument("--seed", type=int, default=20261202)
    p_gen.add_argument("--jobs", type=int, default=44)
    p_gen.add_argument("--skills", type=int, default=64)
    p_gen.add_argument("--resumes", type=int, default=36)
    p_gen.add_argument("--block-dim", type=int, default=4)
    p_gen.set_defaults(func=_cmd_generate)

    p_val = sub.add_parser("validate", help="validate a graph file; exit 2 on errors")
    p_val.add_argument("--graph", required=True)
    p_val.add_argument("--report", default=None)
    p_val.set_defaults(func=_cmd_validate)

    p_run = sub.add_parser("run", help="validate, sample, rank and explain")
    p_run.add_argument("--graph", required=True)
    p_run.add_argument("--config", default=None)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--targets", default=None, help="comma-separated target job ids")
    p_run.add_argument("--targets-file", default=None, help="text/JSON file with target ids")
    p_run.add_argument("--candidates", default=None, help="comma-separated candidate job ids")
    p_run.add_argument("--shard-index", type=int, default=None)
    p_run.add_argument("--shard-count", type=int, default=None)
    p_run.set_defaults(func=_cmd_run)

    p_merge = sub.add_parser("merge", help="merge shard result bundles")
    p_merge.add_argument("--inputs", nargs="+", required=True, help="shard dirs or result_bundle.json paths")
    p_merge.add_argument("--out", required=True)
    p_merge.set_defaults(func=_cmd_merge)

    p_cmp = sub.add_parser("compare", help="deep-compare two result bundles")
    p_cmp.add_argument("--a", required=True)
    p_cmp.add_argument("--b", required=True)
    p_cmp.set_defaults(func=_cmd_compare)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SkillRecError as exc:
        print(json.dumps({"code": "E_PIPELINE", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
