"""Command line entry points for generation, simulation, and revision replay."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import ERROR_CODES, BusinessError, fail
from .generate import DEFAULT_SEED, generate_project
from .impact import build_revision_report
from .report import build_route_map, build_route_svg, build_training_report
from .revision import apply_revisions
from .simulate import simulate_project
from .util import read_json, sha256_file, write_json
from .validate import validate_project, validate_revision_entries


def _load_json(path: Path, what: str, expected_type: type) -> Any:
    try:
        value = read_json(path)
    except FileNotFoundError as exc:
        raise fail("DIVE-E001", f"{what}文件不存在: {path}", path=str(path)) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise fail("DIVE-E001", f"{what}文件不可读或不是合法 JSON: {path}", path=str(path), error=str(exc)) from exc
    if not isinstance(value, expected_type):
        raise fail(
            "DIVE-E001",
            f"{what}根节点类型不符合预期: {path}",
            path=str(path),
            expected_type=expected_type.__name__,
            actual_type=type(value).__name__,
        )
    return value


def _write(path: Path, value: Any) -> None:
    try:
        write_json(path, value)
    except OSError as exc:
        raise fail(
            "DIVE-E016",
            f"输出写入失败: {path}",
            path=str(path),
            error=str(exc),
        ) from exc


def _write_svg(path: Path, content: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + "\n", encoding="utf-8")
    except OSError as exc:
        raise fail(
            "DIVE-E016",
            f"SVG 输出写入失败: {path}",
            path=str(path),
            error=str(exc),
        ) from exc


def _bundle(
    out_dir: Path,
    project: dict[str, Any],
    simulation: dict[str, Any],
    *,
    prefix: str,
    write_svg: bool,
) -> dict[str, str]:
    report = build_training_report(project, simulation)
    route_map = build_route_map(project, simulation, report)
    paths = {
        "simulation": str(out_dir / f"{prefix}simulation.json"),
        "report": str(out_dir / f"{prefix}report.json"),
        "route_map": str(out_dir / f"{prefix}route_map.json"),
    }
    _write(Path(paths["simulation"]), simulation)
    _write(Path(paths["report"]), report)
    _write(Path(paths["route_map"]), route_map)
    if write_svg:
        svg_path = out_dir / f"{prefix}route_map.svg"
        _write_svg(svg_path, build_route_svg(route_map))
        paths["route_map_svg"] = str(svg_path)
    return paths


def _emit(value: Any, *, stream: Any = sys.stdout) -> None:
    stream.write(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def cmd_generate(args: argparse.Namespace) -> int:
    project = generate_project(args.seed)
    out = Path(args.out)
    _write(out, project)
    revisions_out = Path(args.revisions_out) if args.revisions_out else out.with_name("revisions.json")
    _write(revisions_out, project["revisions"])
    _emit(
        {
            "status": "ok",
            "command": "generate",
            "seed": args.seed,
            "project_id": project["project_id"],
            "paths": {"project": str(out), "revisions": str(revisions_out)},
        }
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    project = _load_json(Path(args.project), "工程", dict)
    validate_project(project)
    _emit(
        {
            "status": "ok",
            "command": "validate",
            "project_id": project.get("project_id"),
            "seed": project.get("seed"),
            "segments": len(project["route"]["segments"]),
            "actions": len(project["actions"]),
        }
    )
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    project = _load_json(Path(args.project), "工程", dict)
    validate_project(project)
    simulation = simulate_project(project)
    out_dir = Path(args.out_dir)
    paths = _bundle(
        out_dir,
        project,
        simulation,
        prefix="",
        write_svg=not args.no_svg,
    )
    _emit(
        {
            "status": "ok",
            "command": "simulate",
            "project_id": project["project_id"],
            "seed": project["seed"],
            "summary": simulation["summary"],
            "paths": paths,
        }
    )
    return 0


def cmd_revise(args: argparse.Namespace) -> int:
    project = _load_json(Path(args.project), "工程", dict)
    validate_project(project)
    if args.revisions:
        revisions = _load_json(Path(args.revisions), "修订", list)
    else:
        revisions = project.get("revisions", [])
        if not isinstance(revisions, list):
            raise fail("DIVE-E013", "工程内 revisions 必须是数组")
    validate_revision_entries(project, revisions)

    revised, _applied = apply_revisions(project, revisions)
    revision_report = build_revision_report(project, revisions)
    full_simulation = simulate_project(revised, validate=False)
    out_dir = Path(args.out_dir)
    _write(out_dir / "revised_project.json", revised)
    paths = _bundle(
        out_dir,
        revised,
        full_simulation,
        prefix="",
        write_svg=not args.no_svg,
    )
    revision_path = out_dir / "revision_report.json"
    _write(revision_path, revision_report)
    paths["revised_project"] = str(out_dir / "revised_project.json")
    paths["revision_report"] = str(revision_path)

    status = revision_report["status"]
    _emit(
        {
            "status": status,
            "command": "revise",
            "project_id": project["project_id"],
            "seed": project["seed"],
            "union_scope": revision_report["union_scope"],
            "local_vs_full_matches": revision_report["local_vs_full"]["matches"],
            "invalidation_verification_matches": revision_report["invalidation_verification"]["matches"],
            "first_divergence": revision_report["local_vs_full"]["first_divergence"],
            "summary": revision_report["revised_summary"],
            "paths": paths,
            "errors": revision_report["errors"],
        }
    )
    return 0 if status == "ok" else 2


def _manifest(
    root: Path,
    seed: int,
    project: dict[str, Any],
    baseline: dict[str, Any],
    revised_report: dict[str, Any],
    files: list[Path],
) -> dict[str, Any]:
    file_records = {}
    for path in sorted(files):
        relative = str(path.relative_to(root))
        file_records[relative] = {
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
    return {
        "schema_version": "1.0",
        "document": "dive.manifest",
        "status": revised_report["status"],
        "seed": seed,
        "project_id": project["project_id"],
        "generator": project["generator"],
        "deterministic": True,
        "baseline_summary": baseline["summary"],
        "revised_summary": revised_report["revised_summary"],
        "union_scope": revised_report["union_scope"],
        "local_vs_full_matches": revised_report["local_vs_full"]["matches"],
        "invalidation_verification_matches": revised_report["invalidation_verification"]["matches"],
        "files": file_records,
    }


def cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.out_dir)
    project = generate_project(args.seed)
    _write(root / "project.json", project)
    _write(root / "revisions.json", project["revisions"])
    validation = {
        "status": "ok",
        "project_id": project["project_id"],
        "seed": project["seed"],
        "segments": len(project["route"]["segments"]),
        "actions": len(project["actions"]),
        "events": len(project["events"]),
        "zones": len(project["turbidity"]["zones"]),
    }
    _write(root / "validation.json", validation)

    baseline_sim = simulate_project(project)
    baseline_paths = _bundle(
        root / "baseline",
        project,
        baseline_sim,
        prefix="",
        write_svg=not args.no_svg,
    )

    revised, _applied = apply_revisions(project, project["revisions"])
    revised_report = build_revision_report(project, project["revisions"])
    full_simulation = simulate_project(revised, validate=False)
    revised_paths = _bundle(
        root / "revised",
        revised,
        full_simulation,
        prefix="",
        write_svg=not args.no_svg,
    )
    _write(root / "revised" / "revised_project.json", revised)
    revised_report_path = root / "revised" / "revision_report.json"
    _write(revised_report_path, revised_report)
    revised_paths["revised_project"] = str(root / "revised" / "revised_project.json")
    revised_paths["revision_report"] = str(revised_report_path)

    _write(root / "error_codes.json", ERROR_CODES)

    all_files = [
        root / "project.json",
        root / "revisions.json",
        root / "validation.json",
        root / "error_codes.json",
    ]
    for paths in [baseline_paths, revised_paths]:
        for raw_path in paths.values():
            path = Path(raw_path)
            if path.exists():
                all_files.append(path)
    manifest_path = root / "manifest.json"
    manifest = _manifest(root, args.seed, project, baseline_sim, revised_report, all_files)
    _write(manifest_path, manifest)

    _emit(
        {
            "status": revised_report["status"],
            "command": "demo",
            "project_id": project["project_id"],
            "seed": args.seed,
            "baseline_summary": baseline_sim["summary"],
            "revised_summary": revised_report["revised_summary"],
            "union_scope": revised_report["union_scope"],
            "local_vs_full_matches": revised_report["local_vs_full"]["matches"],
            "invalidation_verification_matches": revised_report["invalidation_verification"]["matches"],
            "first_divergence": revised_report["local_vs_full"]["first_divergence"],
            "paths": {
                "root": str(root),
                "manifest": str(manifest_path),
                "baseline": baseline_paths,
                "revised": revised_paths,
            },
        }
    )
    return 0 if revised_report["status"] == "ok" else 2


def cmd_codes(_args: argparse.Namespace) -> int:
    _emit(ERROR_CODES)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python run.py",
        description="潜水训练路线能见度与修订失效范围推演器",
    )
    parser.add_argument("--version", action="version", version="diveplan 1.0.0")
    sub = parser.add_subparsers(dest="command", required=False)

    generate = sub.add_parser("generate", help="生成固定种子训练工程")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--out", default="outputs/project.json")
    generate.add_argument("--revisions-out", default=None)
    generate.set_defaults(func=cmd_generate)

    validate = sub.add_parser("validate", help="只校验工程")
    validate.add_argument("--project", required=True)
    validate.set_defaults(func=cmd_validate)

    simulate = sub.add_parser("simulate", help="全量推演并输出曲线、报告与路线图")
    simulate.add_argument("--project", required=True)
    simulate.add_argument("--out-dir", default="outputs/baseline")
    simulate.add_argument("--no-svg", action="store_true")
    simulate.set_defaults(func=cmd_simulate)

    revise = sub.add_parser("revise", help="应用修订并执行失效范围局部重算")
    revise.add_argument("--project", required=True)
    revise.add_argument("--revisions", default=None)
    revise.add_argument("--out-dir", default="outputs/revised")
    revise.add_argument("--no-svg", action="store_true")
    revise.set_defaults(func=cmd_revise)

    demo = sub.add_parser("demo", help="一键生成、全量推演、修订与一致性核验")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--out-dir", default="outputs")
    demo.add_argument("--no-svg", action="store_true")
    demo.set_defaults(func=cmd_demo)

    codes = sub.add_parser("codes", help="打印业务错误码口径")
    codes.set_defaults(func=cmd_codes)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    if argv is None:
        argv = list(sys.argv[1:])
    if not argv:
        argv = ["demo"]
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help(sys.stderr)
        return 2
    try:
        return int(args.func(args))
    except BusinessError as exc:
        sys.stderr.write(
            json.dumps(exc.to_dict(), ensure_ascii=False, indent=2, sort_keys=True)
            + "\n"
        )
        return 2
