"""命令行入口：run / readback / query 三个子命令。"""

import argparse
import json
import sys

from . import __version__
from .errors import ComponentError
from .parsing import (
    parse_manuscript,
    parse_rules,
    parse_samples,
    parse_variants,
    parse_versions,
)
from .persistence import check_versions, query_records, write_outputs
from .pipeline import run_pipeline


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m manuscript_lemma",
        description="手稿词形—词元形态切分与归并组件（离线、标准库）",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="读入输入文件并写出对应表与复核清单")
    run.add_argument("--manuscript", required=True)
    run.add_argument("--versions", required=True)
    run.add_argument("--variants", required=True)
    run.add_argument("--rules", required=True)
    run.add_argument("--samples", required=True)
    run.add_argument("--out", required=True, help="输出目录")

    readback = sub.add_parser("readback", help="回读并比对版本描述是否被替换")
    readback.add_argument("--out", required=True)
    readback.add_argument("--versions", required=True)

    query = sub.add_parser("query", help="按阶段/页序/词元回看归并依据")
    query.add_argument("--out", required=True)
    query.add_argument("--stage")
    query.add_argument("--page")
    query.add_argument("--lemma")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            _cmd_run(args)
        elif args.command == "readback":
            report = check_versions(args.out, args.versions)
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        elif args.command == "query":
            records = query_records(
                args.out, stage=args.stage, page=args.page, lemma=args.lemma
            )
            for record in records:
                print(json.dumps(record, ensure_ascii=False, sort_keys=True))
        else:
            parser.error("unknown command")
    except ComponentError as exc:
        sys.stderr.write(exc.render() + "\n")
        return 2
    return 0


def _cmd_run(args):
    paths = {
        "manuscript": args.manuscript,
        "versions": args.versions,
        "variants": args.variants,
        "rules": args.rules,
        "samples": args.samples,
    }
    tokens, _markers = parse_manuscript(paths["manuscript"])
    versions = parse_versions(paths["versions"])
    variants = parse_variants(paths["variants"])
    rules = parse_rules(paths["rules"])
    samples = parse_samples(paths["samples"])
    result = run_pipeline(tokens, versions, variants, rules, samples)
    write_outputs(args.out, result, paths)
    summary = {
        "aligned": len(result["aligned"]),
        "unaligned": len(result["unaligned"]),
        "ambiguous": len(result["review"]),
        "accuracy": result["evaluation"]["accuracy"],
        "out": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))

