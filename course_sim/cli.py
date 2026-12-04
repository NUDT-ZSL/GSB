"""Command-line entry point for the course simulator."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .engine import (
    compare_embedded_truth,
    incremental_recheck,
    query_diagnostic,
    replay_verification,
    simulate_project,
)
from .errors import SchemaError
from .generator import DEFAULT_SEED, generate_project
from .validation import load_project


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(
            value,
            handle,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        handle.write("\n")
    temporary.replace(path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "固定种子课程工程包的护盾/加速/过载层推演、续期证据、"
            "到期跳变、时间线与增量重算验收。"
        )
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"工程包生成种子（默认 {DEFAULT_SEED}）",
    )
    parser.add_argument(
        "--project",
        type=Path,
        help="读取已有课程工程包 JSON；省略时按种子生成",
    )
    parser.add_argument(
        "--output-dir",
        "--outdir",
        "--out-dir",
        dest="output_dir",
        type=Path,
        default=Path("output"),
        help="结果文件目录（默认 output）",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="只校验工程包，不执行推演",
    )
    parser.add_argument(
        "--query",
        action="store_true",
        help="执行按单位/属性/回合的诊断查询并输出 query_result.json",
    )
    parser.add_argument("--unit", help="查询单位标识，例如 U-01")
    parser.add_argument("--attribute", "--attr", help="查询属性名，例如 机动")
    parser.add_argument("--turn", type=int, help="查询逻辑回合")
    return parser


def _atomic_project(args: argparse.Namespace, output_dir: Path) -> tuple[dict, Path]:
    if args.project is not None:
        project_path = args.project
        project = load_project(project_path)
        _write_json(output_dir / "project_used.json", project)
        return project, project_path

    project_path = output_dir / "course_project.json"
    generated = generate_project(args.seed)
    _write_json(project_path, generated)
    loaded = load_project(project_path)
    return loaded, project_path


def _write_outputs(
    output_dir: Path,
    project: dict,
    result: dict,
    *,
    truth_check: dict,
    incremental: dict,
    replay: dict,
) -> list[str]:
    files: dict[str, object] = {
        "simulation_result.json": {
            **result,
            "embedded_truth_check": truth_check,
            "incremental_recheck": incremental,
            "replay_verification": replay,
        },
        "attribute_snapshots.json": {
            "schema_version": "course-sim-attribute-snapshots-v1",
            "seed": result["seed"],
            "turns": result["turns"],
            "snapshots": result["snapshots"],
        },
        "event_sequence.json": {
            "schema_version": "course-sim-event-sequence-v1",
            "seed": result["seed"],
            "events": result["normalized_events"],
        },
        "renewal_comparisons.json": {
            "schema_version": "course-sim-renewal-comparisons-v1",
            "seed": result["seed"],
            "comparisons": result["renewal_comparisons"],
        },
        "expiry_events.json": {
            "schema_version": "course-sim-expiry-events-v1",
            "seed": result["seed"],
            "events": result["expiry_events"],
        },
        "effect_timeline.json": {
            "schema_version": "course-sim-effect-timeline-v1",
            "seed": result["seed"],
            "timeline": result["effect_timeline"],
        },
        "attribute_timeline.json": {
            "schema_version": "course-sim-attribute-timeline-v1",
            "seed": result["seed"],
            "timeline": result["attribute_timeline"],
        },
        "overlimit_diagnostics.json": {
            "schema_version": "course-sim-overlimit-diagnostics-v1",
            "seed": result["seed"],
            "diagnostics": result["overlimit_diagnostics"],
        },
        "rule_modifications.json": {
            "schema_version": "course-sim-rule-modifications-v1",
            "seed": result["seed"],
            "modifications": result["rule_modifications"],
        },
        "embedded_truth_check.json": truth_check,
        "incremental_recheck.json": incremental,
        "replay_verification.json": replay,
    }
    for name, payload in files.items():
        _write_json(output_dir / name, payload)
    return list(files)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        project, project_path = _atomic_project(args, output_dir)
    except SchemaError as exc:
        error = exc.to_dict()
        _write_json(output_dir / "schema_error.json", error)
        print(json.dumps(error, ensure_ascii=False, indent=2))
        return 2
    except OSError as exc:
        error = {"ok": False, "code": "E_IO", "message": str(exc)}
        print(json.dumps(error, ensure_ascii=False, indent=2))
        return 3

    if args.validate_only:
        response = {
            "ok": True,
            "code": "OK",
            "seed": project.get("seed"),
            "project_path": str(project_path),
            "message": "工程包 schema 校验通过",
        }
        print(json.dumps(response, ensure_ascii=False, indent=2))
        return 0

    result = simulate_project(project, validate=False)
    truth_check = compare_embedded_truth(project, result)
    incremental = incremental_recheck(project, validate=False)
    replay = replay_verification(project)

    files = _write_outputs(
        output_dir,
        project,
        result,
        truth_check=truth_check,
        incremental=incremental,
        replay=replay,
    )

    if args.query:
        if args.unit is None or args.attribute is None or args.turn is None:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "code": "E_QUERY",
                        "message": "--query 需要同时提供 --unit、--attribute、--turn",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 4
        try:
            query = query_diagnostic(
                result, args.unit, args.attribute, args.turn
            )
        except ValueError as exc:
            print(
                json.dumps(
                    {"ok": False, "code": "E_QUERY", "message": str(exc)},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 4
        _write_json(output_dir / "query_result.json", query)
        files.append("query_result.json")
        print(json.dumps(query, ensure_ascii=False, indent=2))
    else:
        checks_ok = (
            truth_check["ok"]
            and incremental["consistent"]
            and replay["ok"]
            and result["consistency"]["all_snapshots_match_layer_sum"]
        )
        response = {
            "ok": checks_ok,
            "code": "OK" if checks_ok else "E_CHECK",
            "seed": result["seed"],
            "project_path": str(project_path),
            "output_dir": str(output_dir),
            "files": files,
            "summary": {
                "attribute_snapshots": len(result["snapshots"]),
                "renewal_comparisons": len(result["renewal_comparisons"]),
                "expiry_events": len(result["expiry_events"]),
                "overlimit_observations": len(result["overlimit_diagnostics"]),
                "timeline_digest": result.get("digest"),
            },
            "checks": {
                "embedded_truth": truth_check["ok"],
                "snapshot_layer_sum": result["consistency"][
                    "all_snapshots_match_layer_sum"
                ],
                "incremental_vs_full": incremental["consistent"],
                "replay_deterministic": replay["ok"],
            },
        }
        print(json.dumps(response, ensure_ascii=False, indent=2))
        return 0 if checks_ok else 1


if __name__ == "__main__":
    sys.exit(main())
