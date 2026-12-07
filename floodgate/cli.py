"""Command-line interface for generation, adjudication, and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .generator import SCENARIO_SPECS, generate_scenario
from .runner import adjudicate_files


def _scenario_seed(scenario: str, seed: int | None) -> int:
    if seed is not None:
        return seed
    return int(SCENARIO_SPECS[scenario]["default_seed"])


def _generate(args: argparse.Namespace) -> int:
    scenarios = (
        list(SCENARIO_SPECS) if args.scenario == "all" else [args.scenario]
    )
    out_root = Path(args.out)
    results = []
    for scenario in scenarios:
        target = out_root if len(scenarios) == 1 else out_root / scenario
        result = generate_scenario(
            scenario,
            _scenario_seed(scenario, args.seed),
            str(target),
            pretty=not args.compact,
        )
        results.append(result)
        print(
            f"generated {scenario}: {result['event_count']} events, "
            f"{result['missing_interval_count']} missing intervals -> {result['out_dir']}"
        )
    if args.summary:
        print(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _adjudicate(args: argparse.Namespace) -> int:
    ledger_path = args.ledger or str(Path(args.out) / "ledger.jsonl")
    result = adjudicate_files(
        events_path=args.events,
        scaling_path=args.scaling,
        ledger_path=ledger_path,
        out_dir=args.out,
    )
    summary = result["report"]["summary"]
    print(json.dumps(
        {
            "run_id": result["run_id"],
            "out_dir": result["out_dir"],
            "ledger": result["ledger_summary"],
            "summary": summary,
        },
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ))
    return 0


def _run_sample(args: argparse.Namespace) -> int:
    scenario = args.scenario
    output = Path(args.out)
    generated = generate_scenario(
        scenario,
        _scenario_seed(scenario, args.seed),
        str(output / "sample"),
        pretty=not args.compact,
    )
    result = adjudicate_files(
        events_path=output / "sample" / "events.jsonl",
        scaling_path=output / "sample" / "scaling.json",
        ledger_path=output / "ledger.jsonl",
        out_dir=output / "decision",
    )
    print(
        json.dumps(
            {
                "generated": generated,
                "run_id": result["run_id"],
                "decision_dir": result["out_dir"],
                "ledger": result["ledger_summary"],
                "summary": result["report"]["summary"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _demo(args: argparse.Namespace) -> int:
    out_root = Path(args.out)
    all_results = []
    for scenario in SCENARIO_SPECS:
        sample_dir = out_root / scenario
        generated = generate_scenario(
            scenario,
            _scenario_seed(scenario, args.seed),
            str(sample_dir),
            pretty=not args.compact,
        )
        decision_dir = sample_dir / "decision"
        result = adjudicate_files(
            events_path=sample_dir / "events.jsonl",
            scaling_path=sample_dir / "scaling.json",
            ledger_path=sample_dir / "ledger.jsonl",
            out_dir=decision_dir,
        )
        all_results.append(
            {
                "scenario": scenario,
                "sample_dir": str(sample_dir),
                "decision_dir": str(decision_dir),
                "run_id": result["run_id"],
                "generated": generated,
                "ledger": result["ledger_summary"],
                "summary": result["report"]["summary"],
            }
        )
    manifest = {
        "schema_version": 1,
        "scenarios": all_results,
        "note": "重复执行 demo 对相同样本追加的同 run_id 条目会被账本去重",
    }
    manifest_path = out_root / "demo_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _verify(args: argparse.Namespace) -> int:
    from .verify import verify_sample

    result = verify_sample(
        sample_dir=args.sample,
        decision_dir=args.decision,
        acceptance_out=args.acceptance,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="floodgate",
        description="防洪闸站遥测缺失估计与副本裁决内核（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子的遥测样本")
    generate.add_argument(
        "--scenario",
        default="all",
        choices=["all", *SCENARIO_SPECS.keys()],
    )
    generate.add_argument("--seed", type=int, default=None)
    generate.add_argument("--out", default="samples")
    generate.add_argument("--compact", action="store_true", help="事件采用紧凑 JSON")
    generate.add_argument("--summary", action="store_true")
    generate.set_defaults(func=_generate)

    adjudicate = subparsers.add_parser("adjudicate", help="运行裁决内核")
    adjudicate.add_argument("--events", required=True)
    adjudicate.add_argument("--scaling", required=True)
    adjudicate.add_argument(
        "--ledger",
        default=None,
        help="审计账本路径；省略时使用 <out>/ledger.jsonl",
    )
    adjudicate.add_argument("--out", required=True)
    adjudicate.set_defaults(func=_adjudicate)

    run_sample = subparsers.add_parser(
        "run-sample", help="生成单个场景并立即裁决"
    )
    run_sample.add_argument("--scenario", required=True, choices=list(SCENARIO_SPECS))
    run_sample.add_argument("--seed", type=int, default=None)
    run_sample.add_argument("--out", required=True)
    run_sample.add_argument("--compact", action="store_true")
    run_sample.set_defaults(func=_run_sample)

    demo = subparsers.add_parser("demo", help="生成并裁决全部验收场景")
    demo.add_argument("--out", default="samples")
    demo.add_argument("--seed", type=int, default=None)
    demo.add_argument("--compact", action="store_true")
    demo.set_defaults(func=_demo)

    verify = subparsers.add_parser(
        "verify", help="用生成器真值核验盲区估计与裁决"
    )
    verify.add_argument("--sample", required=True)
    verify.add_argument("--decision", required=True)
    verify.add_argument("--acceptance", default=None)
    verify.set_defaults(func=_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as error:
        if getattr(args, "command", None) == "verify":
            print(f"verification failed: {error}", file=sys.stderr)
        else:
            print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

