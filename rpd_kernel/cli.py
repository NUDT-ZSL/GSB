"""Command line entry point for the local RPD design kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .diagnostics import build_diagnostic_bundle, write_diagnostic_html
from .errors import BusinessError
from .incremental import IncrementalRunner
from .kernel import DesignKernel
from .model import Project
from .sample import write_sample
from .session import DesignSession
from .verification import verify_sample


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise BusinessError(
            "E_FILE_NOT_FOUND",
            str(path),
            "文件不存在",
        ) from error
    except json.JSONDecodeError as error:
        raise BusinessError(
            "E_JSON_PARSE",
            f"{path}:{error.lineno}:{error.colno}",
            "JSON 解析失败",
            {"error": error.msg},
        ) from error


def _write_json(path: Path | None, value: Any) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if path is None:
        print(text, end="")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(str(path))


def _project(args: argparse.Namespace) -> tuple[dict[str, Any], Project]:
    project_path = Path(args.project)
    data = _load_json(project_path)
    return data, Project.from_dict(data)


def cmd_generate(args: argparse.Namespace) -> int:
    project_path, annotation_path = write_sample(
        Path(args.out),
        args.seed,
        force=args.force,
    )
    print(str(project_path))
    print(str(annotation_path))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    data = _load_json(Path(args.project))
    project = Project.from_dict(data)
    result = {
        "status": "OK",
        "project_id": project.data["project_id"],
        "seed": project.data["seed"],
        "teeth": len(project.teeth),
        "components": len(project.components),
        "edges": len(project.edges),
        "operations": len(project.operations),
        "rules": len(project.rules),
        "revisions": len(project.revisions),
    }
    _write_json(Path(args.json) if args.json else None, result)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    _, project = _project(args)
    kernel = DesignKernel(project)
    snapshots = kernel.replay()
    result = {
        "project_id": project.data["project_id"],
        "seed": project.data["seed"],
        "steps": snapshots,
        "summary": {
            "step_count": len(snapshots),
            "design_pass_count": sum(
                1 for snapshot in snapshots if snapshot["design_status"] == "PASS"
            ),
            "design_fail_count": sum(
                1 for snapshot in snapshots if snapshot["design_status"] == "FAIL"
            ),
        },
    }
    if args.json:
        _write_json(Path(args.json), result)
    else:
        _print_steps(snapshots)
    if args.annotations:
        annotations = _load_json(Path(args.annotations))
        report = verify_sample(project.data, annotations)
        if report["status"] != "PASS":
            _write_json(None, report)
            return 1
        print("annotations: PASS", file=sys.stderr)
    return 0


def cmd_revise(args: argparse.Namespace) -> int:
    _, project = _project(args)
    runner = IncrementalRunner(project)
    report = runner.run_revision(args.revision)
    if args.json:
        _write_json(Path(args.json), report)
    else:
        print(f"revision: {report['revision_id']}")
        print(f"affected components: {', '.join(report['affected_components'])}")
        print(f"affected teeth: {', '.join(report['affected_teeth'])}")
        print(f"consistent: {report['consistent']}")
        print(report["consistency_report"]["message"])
    return 0 if report["consistent"] else 1


def cmd_undo(args: argparse.Namespace) -> int:
    _, project = _project(args)
    scenario = next(
        (item for item in project.undo_scenarios if item["id"] == args.scenario),
        None,
    )
    if scenario is None:
        raise BusinessError(
            "E_UNKNOWN_UNDO_SCENARIO",
            "$.undo_scenarios",
            f"撤销场景 {args.scenario!r} 不存在",
        )
    session = DesignSession(project)
    session.run_sequence()
    result = None
    for _ in range(scenario["undo_steps"]):
        result = session.undo()
    output = {
        "scenario": scenario,
        "result": result,
    }
    if args.json:
        _write_json(Path(args.json), output)
    else:
        print(f"status: {result['status']}")
        print(f"consistent: {result['consistent']}")
        print(f"restored step: {result.get('restored_step')}")
        print(result["message"])
    return 0 if result["consistent"] else 1


def cmd_diagnose(args: argparse.Namespace) -> int:
    _, project = _project(args)
    output = write_diagnostic_html(project, Path(args.out))
    bundle = build_diagnostic_bundle(project)
    print(f"diagnostic: {output}")
    print(f"bundle_sha256: {bundle['bundle_sha256']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    project_data = _load_json(Path(args.project))
    annotations = _load_json(Path(args.annotations))
    report = verify_sample(
        project_data,
        annotations,
        diagnostic_path=Path(args.html),
    )
    if args.json:
        _write_json(Path(args.json), report)
    else:
        print(f"status: {report['status']}")
        for check in report["checks"]:
            print(f"- {check['name']}: {check['status']}")
        print(f"truth differences: {report['truth_difference_count']}")
    return 0 if report["status"] == "PASS" else 1


def _print_steps(snapshots: list[dict[str, Any]]) -> None:
    print("STEP  ID      DESIGN  PRIMARY                    FAILURES")
    for snapshot in snapshots:
        print(
            f"{snapshot['step']:>4}  "
            f"{snapshot['operation']['id']:<7} "
            f"{snapshot['design_status']:<7} "
            f"{snapshot['design_primary_label']:<26} "
            f"{','.join(snapshot['design_failure_codes']) or '-'}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rpd-kernel",
        description="可摘局部义齿设计推演内核（仅标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="生成固定种子工程与冻结标注")
    generate.add_argument("--seed", type=int, default=424242)
    generate.add_argument("--out", default="data")
    generate.add_argument("--force", action="store_true")
    generate.set_defaults(func=cmd_generate)

    validate = sub.add_parser("validate", help="校验工程字段、引用与范围")
    validate.add_argument("--project", default="data/project.json")
    validate.add_argument("--json")
    validate.set_defaults(func=cmd_validate)

    run = sub.add_parser("run", help="执行原始操作序列")
    run.add_argument("--project", default="data/project.json")
    run.add_argument("--annotations")
    run.add_argument("--json")
    run.set_defaults(func=cmd_run)

    revise = sub.add_parser("revise", help="执行局部修订的增量一致性比对")
    revise.add_argument("--project", default="data/project.json")
    revise.add_argument("--revision", required=True)
    revise.add_argument("--json")
    revise.set_defaults(func=cmd_revise)

    undo = sub.add_parser("undo", help="执行撤销与全序列回放比对")
    undo.add_argument("--project", default="data/project.json")
    undo.add_argument("--scenario", required=True)
    undo.add_argument("--json")
    undo.set_defaults(func=cmd_undo)

    diagnose = sub.add_parser("diagnose", help="生成本地静态诊断 HTML")
    diagnose.add_argument("--project", default="data/project.json")
    diagnose.add_argument("--out", default="reports/diagnostic.html")
    diagnose.set_defaults(func=cmd_diagnose)

    verify = sub.add_parser("verify", help="按冻结标注执行完整验收")
    verify.add_argument("--project", default="data/project.json")
    verify.add_argument("--annotations", default="data/annotations.json")
    verify.add_argument("--html", default="reports/diagnostic.html")
    verify.add_argument("--json")
    verify.set_defaults(func=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as error:
        print(
            json.dumps(error.to_dict(), ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 2
    except FileExistsError as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
