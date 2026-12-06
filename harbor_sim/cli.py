"""Command-line interface for local simulation files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Sequence

from .engine import (
    Simulator,
    compare_rules,
    diagnose,
    load_snapshot,
    resume_from_snapshot,
    simulate,
)
from .errors import HarborError
from .loader import load_rules, load_scenario


DEFAULT_SCENARIO = "data/sample_scenario.json"
DEFAULT_RULES_V1 = "data/rules_v1.json"
DEFAULT_RULES_V2 = "data/rules_v2.json"


def _emit(value: Any, output: str | None = None) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False)
    if output:
        Path(output).write_text(text + "\n", encoding="utf-8")
        print(output)
    else:
        print(text)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scenario",
        default=DEFAULT_SCENARIO,
        help=f"scenario JSON file (default: {DEFAULT_SCENARIO})",
    )


def _add_rules(parser: argparse.ArgumentParser, name: str = "--rules") -> None:
    parser.add_argument(
        name,
        dest=name.lstrip("-").replace("-", "_"),
        default=DEFAULT_RULES_V1,
        help=f"rules JSON file (default: {DEFAULT_RULES_V1})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="simulator.py",
        description="海港引航训练引航技能冷却复盘模拟器",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="validate scenario and rules")
    _add_common(validate)
    _add_rules(validate)
    validate.add_argument("--rules-b")

    sim = subparsers.add_parser("simulate", help="simulate one rules version")
    _add_common(sim)
    _add_rules(sim)
    sim.add_argument("--out")

    compare = subparsers.add_parser("compare", help="compare two rules versions")
    _add_common(compare)
    compare.add_argument("--rules-a", default=DEFAULT_RULES_V1)
    compare.add_argument("--rules-b", default=DEFAULT_RULES_V2)
    compare.add_argument("--out")

    diag = subparsers.add_parser("diagnose", help="show unit availability diagnosis")
    _add_common(diag)
    _add_rules(diag)
    diag.add_argument("--turn", type=int, required=True)
    diag.add_argument("--unit", required=True)
    diag.add_argument("--skill")
    diag.add_argument("--out")

    snapshot = subparsers.add_parser("snapshot", help="save an end-of-turn snapshot")
    _add_common(snapshot)
    _add_rules(snapshot)
    snapshot.add_argument("--turn", type=int, required=True)
    snapshot.add_argument("--out", required=True)

    resume = subparsers.add_parser("resume", help="continue from a snapshot")
    _add_common(resume)
    _add_rules(resume)
    resume.add_argument("--snapshot", required=True)
    resume.add_argument("--out")

    selftest = subparsers.add_parser(
        "selftest",
        help="verify deterministic sample expectations and snapshot equivalence",
    )
    _add_common(selftest)
    selftest.add_argument("--rules-a", default=DEFAULT_RULES_V1)
    selftest.add_argument("--rules-b", default=DEFAULT_RULES_V2)
    selftest.add_argument("--out")
    return parser


def _command(args: argparse.Namespace) -> Any:
    if args.command == "validate":
        scenario = load_scenario(args.scenario)
        rules = load_rules(args.rules)
        second = load_rules(args.rules_b) if args.rules_b else None
        return {
            "ok": True,
            "scenario": {
                "scenario_id": scenario.scenario_id,
                "seed": scenario.seed,
                "units": len(scenario.units),
                "skills": len(scenario.skills),
                "turns": len(scenario.turns),
            },
            "rules": [
                {
                    "version_id": rules.version_id,
                    "charge_recovery_policy": rules.charge_recovery_policy,
                }
            ]
            + (
                [
                    {
                        "version_id": second.version_id,
                        "charge_recovery_policy": second.charge_recovery_policy,
                    }
                ]
                if second is not None
                else []
            ),
        }
    if args.command == "simulate":
        return simulate(load_scenario(args.scenario), load_rules(args.rules)).to_dict()
    if args.command == "compare":
        return compare_rules(
            load_scenario(args.scenario),
            load_rules(args.rules_a),
            load_rules(args.rules_b),
        )
    if args.command == "diagnose":
        return diagnose(
            load_scenario(args.scenario),
            load_rules(args.rules),
            args.turn,
            args.unit,
            args.skill,
        )
    if args.command == "snapshot":
        scenario = load_scenario(args.scenario)
        run = simulate(scenario, load_rules(args.rules))
        value = run.snapshot(args.turn)
        value["scenario_id"] = scenario.scenario_id
        value["scenario_seed"] = scenario.seed
        _emit(value, args.out)
        return None
    if args.command == "resume":
        return resume_from_snapshot(
            load_scenario(args.scenario),
            load_rules(args.rules),
            load_snapshot(args.snapshot),
        ).to_dict()
    if args.command == "selftest":
        from .selftest import run_selftest

        return run_selftest(
            load_scenario(args.scenario),
            load_rules(args.rules_a),
            load_rules(args.rules_b),
        )
    raise HarborError("E_INTERNAL", f"unsupported command {args.command!r}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = _command(args)
        if result is not None:
            _emit(result, getattr(args, "out", None))
        return 0
    except HarborError as exc:
        _emit(exc.to_dict())
        return 1
    except (OSError, ValueError, TypeError) as exc:
        wrapped = HarborError("E_INTERNAL", str(exc))
        _emit(wrapped.to_dict())
        return 1


if __name__ == "__main__":
    sys.exit(main())
