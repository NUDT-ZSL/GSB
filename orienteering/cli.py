"""Command-line interface for the orienteering diagnostics."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .analysis import AnalysisSnapshot, analyze, terrain_report
from .diagnostic import format_query_text, query_checkpoint
from .generator import DEFAULT_SEED, build_default_dataset
from .incremental import (
    RevisionSpec,
    TerrainChange,
    revise_and_compare,
)
from .model import Dataset, dataset_path, load_dataset, save_dataset


def _json_dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _load_or_generate(path_text: str | None) -> tuple[Dataset, Path]:
    target = dataset_path(path_text)
    if target.exists():
        return load_dataset(target), target
    dataset = build_default_dataset(DEFAULT_SEED)
    save_dataset(dataset, target)
    return dataset, target


def _parse_pair(text: str, label: str) -> tuple[int, int]:
    parts = text.split(",")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"{label} 需要 x,y 格式")
    try:
        return int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{label} 坐标必须为整数") from exc


def _parse_triplet(text: str, label: str) -> tuple[int, int, int]:
    parts = text.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"{label} 需要 x,y,value 格式")
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{label} 必须为整数") from exc


def _parse_terrain_elevation(text: str) -> tuple[int, int, int]:
    return _parse_triplet(text, "--terrain-elev")


def _parse_terrain_passable(text: str) -> tuple[int, int, int]:
    x, y, value = _parse_triplet(text, "--terrain-passable")
    if value not in (0, 1):
        raise argparse.ArgumentTypeError("--terrain-passable 第三项只能是 0 或 1")
    return x, y, value


def _parse_terrain_contour(text: str) -> tuple[int, int, int]:
    x, y, value = _parse_triplet(text, "--terrain-contour")
    if value not in (0, 1):
        raise argparse.ArgumentTypeError("--terrain-contour 第三项只能是 0 或 1")
    return x, y, value


def _revision_from_args(args: argparse.Namespace) -> RevisionSpec:
    terrain_values: dict[tuple[int, int], dict[str, Any]] = {}
    for x, y, elevation in getattr(args, "terrain_elev", []) or []:
        terrain_values.setdefault((x, y), {})["elevation"] = elevation
    for x, y, value in getattr(args, "terrain_passable", []) or []:
        terrain_values.setdefault((x, y), {})["passable"] = bool(value)
    for x, y, value in getattr(args, "terrain_contour", []) or []:
        terrain_values.setdefault((x, y), {})["contour"] = bool(value)
    changes = [
        TerrainChange(
            x=x,
            y=y,
            elevation=values.get("elevation"),
            passable=values.get("passable"),
            contour=values.get("contour"),
        )
        for (x, y), values in sorted(terrain_values.items())
    ]
    move_x = getattr(args, "x", None)
    move_y = getattr(args, "y", None)
    move_to = getattr(args, "move_to", None)
    if move_to:
        move_x, move_y = move_to
    return RevisionSpec(
        checkpoint_id=getattr(args, "revision_checkpoint", None),
        x=move_x,
        y=move_y,
        radius=getattr(args, "radius", None),
        terrain_changes=changes,
    )


def _snapshot_summary(snapshot: AnalysisSnapshot) -> dict[str, Any]:
    scan = next(iter(snapshot.scan_results.values()))
    channel_results = {
        str(cid): {
            "ray_visible_count": len(snapshot.ray_results[cid].visible),
            "ray_blocked_count": len(snapshot.ray_results[cid].blocked),
            "scan_visible_count": len(snapshot.scan_results[cid].visible),
            "scan_blocked_count": len(snapshot.scan_results[cid].blocked),
            "difference_count": snapshot.comparisons[cid]["difference_count"],
            "difference_causes": snapshot.comparisons[cid]["difference_causes"],
            "visible_fingerprint": snapshot.checkpoint_summary(cid)[
                "visible_fingerprint"
            ],
        }
        for cid in snapshot.dataset.course_order
    }
    return {
        "scan_parameters": {
            "angle_step_deg": scan.angle_step_deg,
            "radial_step": scan.radial_step,
        },
        "channel_results": channel_results,
        "evidence_graph": snapshot.graph.to_dict(),
        "reachability": snapshot.reachability,
        "track_replay": snapshot.replay,
        "attribution": {
            str(cid): snapshot.diagnoses[cid]
            for cid in snapshot.dataset.course_order
        },
    }


def _revision_report(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "revision": result["revision"],
        "dependency_closure": result["dependency_closure"],
        "comparison": result["comparison"],
        "incremental_summary": _snapshot_summary(result["incremental"]),
        "full_summary": _snapshot_summary(result["full"]),
    }


def _format_terrain(dataset: Dataset) -> str:
    report = terrain_report(dataset)
    lines = [
        "地形解析结果",
        f"种子={dataset.seed} 尺寸={report['terrain']['width']}x"
        f"{report['terrain']['height']} 等高距={report['terrain']['contour_interval']} "
        f"不可通行格={report['terrain']['ridge_cell_count']}",
        "",
        "逐格可通行表（1=可通行，0=不可通行）：",
        "    " + "".join(str(x % 10) for x in range(report["terrain"]["width"])),
    ]
    for y, row in enumerate(report["passability_table"]):
        lines.append(f"{y:3d} " + "".join(str(value) for value in row))
    lines.extend(["", "等高线邻接关系（8 邻接）："])
    if report["contour_adjacency"]:
        for key, neighbours in report["contour_adjacency"].items():
            lines.append(f"  ({key}) -> {neighbours}")
    else:
        lines.append("  无等高线格")
    lines.append(f"等高线连通分量数={report['contour_component_count']}")
    lines.extend(["", "检查点清单："])
    for cp in report["checkpoints"]:
        lines.append(
            f"  CP{cp['id']} {cp['name']} 位置=({cp['x']},{cp['y']}) "
            f"半径={cp['radius']} 说明={cp['description']}"
        )
    lines.append(
        f"  START 位置=({dataset.start.x},{dataset.start.y}) 半径={dataset.start.radius}"
    )
    return "\n".join(lines)


def _format_analyze(snapshot: AnalysisSnapshot) -> str:
    dataset = snapshot.dataset
    scan = next(iter(snapshot.scan_results.values()))
    cps = dataset.checkpoint_map()
    lines: list[str] = [
        "定向赛事技术诊断（全量）",
        f"种子={dataset.seed} 扫描角步={scan.angle_step_deg}° "
        f"径向步={scan.radial_step}",
        "",
        "双通道通视对照：",
    ]
    for cid in dataset.course_order:
        comparison = snapshot.comparisons[cid]
        lines.append(
            f"  CP{cid} 射线可见={len(snapshot.ray_results[cid].visible)} "
            f"扫描可见={len(snapshot.scan_results[cid].visible)} "
            f"差异={comparison['difference_count']} {comparison['difference_causes']}"
        )
        for item in comparison["differences"][:8]:
            lines.append(
                f"    - {item['cell']} {item['cause']} 严格来源={item['strict_source']}"
            )
        if comparison["difference_count"] > 8:
            lines.append(
                f"    ... 其余 {comparison['difference_count'] - 8} 格见 --json"
            )
    lines.extend(["", "证据有向图逐边来源："])
    if snapshot.graph.edges:
        for edge in snapshot.graph.edges:
            data = edge.to_dict()
            lines.append(
                f"  {data['from']} -> {data['to']} 来源={data['visibility_source']} "
                f"距离={data['distance']} 扫描一致={data['scan_agrees']}"
            )
    else:
        lines.append("  无可见证据边")
    lines.append("断链的计划后继边：")
    if snapshot.graph.broken_edges:
        for edge in snapshot.graph.broken_edges:
            data = edge.to_dict()
            lines.append(
                f"  {data['from']} -> {data['to']} 遮挡={data['blocker']}"
            )
    else:
        lines.append("  无")
    lines.append("证据图邻接表：")
    for node in [0] + dataset.course_order:
        label = "START" if node == 0 else cps[node].name
        lines.append(
            f"  {label}: {snapshot.graph.adjacency.get(node, [])}"
        )
    lines.extend(["", "可达性与最短合法打卡顺序："])
    for cid in dataset.course_order:
        reach = snapshot.reachability["per_checkpoint"][cid]
        lines.append(
            f"  CP{cid}: 取证可达={reach['graph_reachable']} "
            f"最短取证链={reach['shortest_visibility_path']['path_label']} "
            f"严格顺序可达={reach['course_reachable']}"
        )
        if reach["broken_at"]:
            lines.append(f"    断链：{reach['broken_at']}")
    lines.append(
        f"  最短合法打卡顺序：{snapshot.reachability['sequence_label']}"
    )
    if snapshot.reachability["sequence_break"]:
        lines.append(f"  顺序断点：{snapshot.reachability['sequence_break']}")
    lines.extend(["", "反向归因与漏打卡复核："])
    for cid in dataset.course_order:
        diagnosis = snapshot.diagnoses[cid]
        lines.append(
            f"  CP{cid}: 分支={diagnosis['selected_branch']}；"
            f"{diagnosis['conclusion']}"
        )
    lines.extend(["", "内嵌真值验收："])
    lines.append(
        f"  逐检查点视域真值：{'通过' if snapshot.visibility_truth_verification['ok'] else '失败'}"
    )
    for item in snapshot.visibility_truth_verification["results"]:
        lines.append(
            f"    CP{item['checkpoint']}: {'通过' if item['ok'] else '失败'} "
            f"可见格={item['actual_visible_count']} 指纹={item['actual_fingerprint']}"
        )
    lines.append(
        f"  三类归因样本：{'通过' if snapshot.truth_verification['ok'] else '失败'}"
    )
    for item in snapshot.truth_verification["cases"]:
        lines.append(
            f"    {item['case']} CP{item['checkpoint']}: "
            f"{'通过' if item['ok'] else '失败'} 分支={item['detail']['selected_branch']}"
        )
    return "\n".join(lines)


def _format_list(dataset: Dataset) -> str:
    lines = ["检查点清单："]
    for cp in dataset.checkpoints:
        lines.append(
            f"  CP{cp.id} {cp.name} ({cp.x},{cp.y}) 半径={cp.radius} "
            f"{cp.description}"
        )
    lines.append("内嵌真值样本：")
    for truth in dataset.truths:
        lines.append(
            f"  {truth['case']} -> CP{truth['checkpoint']} "
            f"期望分支={truth['expected_branch']}"
        )
    lines.append(
        "轨迹事件："
    )
    for event in dataset.track_events:
        lines.append(f"  {event.to_dict()}")
    return "\n".join(lines)


def _format_revision(result: dict[str, Any]) -> str:
    closure = result["dependency_closure"]
    comparison = result["comparison"]
    lines = [
        "修订依赖闭包与增量/全量对照",
        f"修订参数={result['revision']}",
        f"受地形影响视域重算={closure['visibility_recompute']}",
        f"可达性传播闭包={closure['reachability_closure']}",
        f"闭包规则={closure['closure_rule']}",
        "",
        f"增量/全量一致={comparison['equal']} 差异数={comparison['difference_count']}",
        f"差异集={comparison['difference_set']}",
    ]
    return "\n".join(lines)


def _cmd_generate(args: argparse.Namespace) -> int:
    dataset = build_default_dataset(args.seed)
    target = save_dataset(dataset, args.output)
    print(f"已生成固定种子数据集：{target}")
    print(
        f"尺寸={dataset.terrain.width}x{dataset.terrain.height} "
        f"检查点={len(dataset.checkpoints)} "
        f"真值样本={len(dataset.truths)}"
    )
    return 0


def _cmd_terrain(args: argparse.Namespace) -> int:
    dataset, target = _load_or_generate(args.data)
    if args.json:
        report = terrain_report(dataset)
        report["data_file"] = str(target)
        print(_json_dump(report))
    else:
        print(f"数据文件：{target}")
        print(_format_terrain(dataset))
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    dataset, target = _load_or_generate(args.data)
    if args.json:
        print(_json_dump(dataset.to_dict()))
    else:
        print(f"数据文件：{target}")
        print(_format_list(dataset))
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    dataset, target = _load_or_generate(args.data)
    snapshot = analyze(
        dataset,
        angle_step_deg=args.scan_angle_step,
        radial_step=args.scan_radial_step,
    )
    if args.json:
        data = snapshot.to_dict(include_cells=not args.compact)
        data["data_file"] = str(target)
        if args.compact:
            for cid in dataset.course_order:
                data["visibility"][str(cid)]["ray"]["visible"] = None
                data["visibility"][str(cid)]["scan"]["visible"] = None
        print(_json_dump(data))
    else:
        print(f"数据文件：{target}")
        print(_format_analyze(snapshot))
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    cid = args.checkpoint_id
    if args.checkpoint_option is not None:
        if cid is not None and cid != args.checkpoint_option:
            print("位置参数检查点号与 --checkpoint 不一致", file=sys.stderr)
            return 2
        cid = args.checkpoint_option
    if cid is None:
        print("query 需要检查点号，例如：python3 main.py query 2", file=sys.stderr)
        return 2
    dataset, target = _load_or_generate(args.data)
    if cid not in dataset.checkpoint_map():
        print(f"未知检查点：{cid}", file=sys.stderr)
        return 2
    if (
        args.revision_checkpoint is None
        and (
            args.x is not None
            or args.y is not None
            or args.radius is not None
            or args.move_to is not None
        )
    ):
        args.revision_checkpoint = cid
    revision = _revision_from_args(args)
    revision_result = None
    if revision.changed():
        revision_result = revise_and_compare(
            dataset,
            revision,
            angle_step_deg=args.scan_angle_step,
            radial_step=args.scan_radial_step,
        )
        snapshot = revision_result["full"]
    else:
        snapshot = analyze(
            dataset,
            angle_step_deg=args.scan_angle_step,
            radial_step=args.scan_radial_step,
        )
    data = query_checkpoint(snapshot, cid, include_grid=not args.no_grid)
    if revision_result is not None:
        data["revision_comparison"] = _revision_report(revision_result)
    if args.json:
        data["data_file"] = str(target)
        print(_json_dump(data))
    else:
        print(f"数据文件：{target}")
        print(format_query_text(data))
        if revision_result is not None:
            print("")
            print(_format_revision(revision_result))
    return 0


def _cmd_revise(args: argparse.Namespace) -> int:
    dataset, target = _load_or_generate(args.data)
    if args.revision_checkpoint is None and args.checkpoint_id is not None:
        args.revision_checkpoint = args.checkpoint_id
    revision = _revision_from_args(args)
    if not revision.changed():
        print("revise 需要至少一种修订参数", file=sys.stderr)
        return 2
    if revision.checkpoint_id is not None:
        try:
            dataset.checkpoint(revision.checkpoint_id)
        except Exception:
            print(f"未知检查点：{revision.checkpoint_id}", file=sys.stderr)
            return 2
    result = revise_and_compare(
        dataset,
        revision,
        angle_step_deg=args.scan_angle_step,
        radial_step=args.scan_radial_step,
    )
    if args.json:
        data = _revision_report(result)
        data["data_file"] = str(target)
        print(_json_dump(data))
    else:
        print(f"数据文件：{target}")
        print(_format_revision(result))
    return 0


def _run_acceptance(dataset: Dataset) -> dict[str, Any]:
    snapshot = analyze(dataset)
    checks: list[dict[str, Any]] = []
    checks.append(
        {
            "name": "逐检查点通视真值",
            "ok": snapshot.visibility_truth_verification["ok"],
            "detail": snapshot.visibility_truth_verification,
        }
    )
    checks.append(
        {
            "name": "山脊/越界/顺序互斥归因真值",
            "ok": snapshot.truth_verification["ok"],
            "detail": snapshot.truth_verification,
        }
    )
    channel_diff = sum(
        snapshot.comparisons[cid]["difference_count"]
        for cid in dataset.course_order
    )
    checks.append(
        {
            "name": "双通道差异可核对",
            "ok": channel_diff > 0
            and all(
                snapshot.comparisons[cid]["strict_method"] == "ray"
                for cid in dataset.course_order
            ),
            "detail": {
                "difference_count": channel_diff,
                "strict_method": "ray",
            },
        }
    )
    revisions = [
        (
            "检查点 CP2 位置修订",
            RevisionSpec(checkpoint_id=2, x=14, y=5),
        ),
        (
            "地形山脊格修订",
            RevisionSpec(
                terrain_changes=[
                    TerrainChange(8, 8, elevation=5, passable=True)
                ]
            ),
        ),
        (
            "检查点 CP4 越界修订",
            RevisionSpec(checkpoint_id=4, x=22, y=4),
        ),
    ]
    revision_details: list[dict[str, Any]] = []
    for name, revision in revisions:
        result = revise_and_compare(
            dataset,
            revision,
        )
        ok = (
            result["comparison"]["equal"]
            and bool(result["dependency_closure"]["visibility_recompute"])
        )
        revision_details.append(
            {
                "name": name,
                "ok": ok,
                "revision": result["revision"],
                "dependency_closure": result["dependency_closure"],
                "comparison": result["comparison"],
            }
        )
    checks.append(
        {
            "name": "修订后增量/全量差异为空",
            "ok": all(item["ok"] for item in revision_details),
            "detail": revision_details,
        }
    )
    return {
        "ok": all(check["ok"] for check in checks),
        "checks": checks,
        "visibility_truth": snapshot.visibility_truth_verification,
        "attribution_truth": snapshot.truth_verification,
        "track_replay": snapshot.replay,
        "reachability": snapshot.reachability,
    }


def _cmd_verify(args: argparse.Namespace) -> int:
    dataset, target = _load_or_generate(args.data)
    result = _run_acceptance(dataset)
    if args.json:
        data = dict(result)
        data["data_file"] = str(target)
        print(_json_dump(data))
    else:
        print(f"数据文件：{target}")
        print("验收结果：" + ("全部通过" if result["ok"] else "存在失败"))
        for check in result["checks"]:
            print(f"  [{ 'PASS' if check['ok'] else 'FAIL'}] {check['name']}")
            if check["name"] == "山脊/越界/顺序互斥归因真值":
                for case in check["detail"]["cases"]:
                    print(
                        f"    {case['case']} CP{case['checkpoint']}: "
                        f"{'PASS' if case['ok'] else 'FAIL'} -> "
                        f"{case['detail']['selected_branch']}"
                    )
            if check["name"] == "修订后增量/全量差异为空":
                for item in check["detail"]:
                    print(
                        f"    {item['name']}: "
                        f"{'PASS' if item['ok'] else 'FAIL'} "
                        f"差异={item['comparison']['difference_count']} "
                        f"增量重算={item['dependency_closure']['visibility_recompute']}"
                    )
        print(
            f"最短合法打卡顺序：{result['reachability']['sequence_label']}；"
            f"断点={result['reachability']['sequence_break']}"
        )
        print(
            f"漏打/无效打卡：missing={result['track_replay']['missing_checkpoints']} "
            f"invalid={[item['checkpoint'] for item in result['track_replay']['invalid_punches']]}"
        )
    return 0 if result["ok"] else 1


def _add_analysis_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data", help="JSON 数据文件；缺省为 generated/terrain_seed42.json")
    parser.add_argument(
        "--scan-angle-step",
        type=float,
        default=None,
        help="扫描角步（度），缺省使用数据集参数",
    )
    parser.add_argument(
        "--scan-radial-step",
        type=float,
        default=None,
        help="扫描径向步（格），缺省使用数据集参数",
    )


def _add_revision_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--revision-checkpoint", type=int, help="要修订的检查点号")
    parser.add_argument("--x", type=int, help="检查点新 x 坐标")
    parser.add_argument("--y", type=int, help="检查点新 y 坐标")
    parser.add_argument(
        "--move-to",
        type=lambda value: _parse_pair(value, "--move-to"),
        help="检查点新位置 x,y",
    )
    parser.add_argument("--radius", type=int, help="检查点新视野半径")
    parser.add_argument(
        "--terrain-elev",
        action="append",
        type=_parse_terrain_elevation,
        default=[],
        help="地形高程修订 x,y,elevation，可重复",
    )
    parser.add_argument(
        "--terrain-passable",
        action="append",
        type=_parse_terrain_passable,
        default=[],
        help="地形可通行性修订 x,y,0|1，可重复",
    )
    parser.add_argument(
        "--terrain-contour",
        action="append",
        type=_parse_terrain_contour,
        default=[],
        help="地形等高线标记修订 x,y,0|1，可重复",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description=(
            "定向运动赛事通视、证据链与漏打卡归因诊断。"
            "仅使用 Python 标准库。"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", aliases=["init"], help="按固定种子生成数据")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument(
        "--output",
        default=str(dataset_path()),
        help="输出 JSON 路径",
    )
    generate.set_defaults(func=_cmd_generate)

    terrain = subparsers.add_parser(
        "terrain",
        aliases=["parse", "parse-terrain"],
        help="解析地形并输出通行表/等高线/检查点",
    )
    terrain.add_argument("--data", help="JSON 数据文件")
    terrain.add_argument("--json", action="store_true")
    terrain.set_defaults(func=_cmd_terrain)

    list_cmd = subparsers.add_parser("list", help="列出检查点、真值与轨迹事件")
    list_cmd.add_argument("--data", help="JSON 数据文件")
    list_cmd.add_argument("--json", action="store_true")
    list_cmd.set_defaults(func=_cmd_list)

    analyze_cmd = subparsers.add_parser(
        "analyze",
        aliases=["full"],
        help="执行全量通视、证据图与归因",
    )
    _add_analysis_options(analyze_cmd)
    analyze_cmd.add_argument("--json", action="store_true")
    analyze_cmd.add_argument(
        "--compact", action="store_true", help="JSON 不包含完整可见格集合"
    )
    analyze_cmd.set_defaults(func=_cmd_analyze)

    query = subparsers.add_parser(
        "query",
        aliases=["diagnose", "view", "checkpoint", "inspect"],
        help="按检查点号查询诊断视图",
    )
    query.add_argument("checkpoint_id", nargs="?", type=int)
    query.add_argument("--checkpoint", dest="checkpoint_option", type=int)
    _add_analysis_options(query)
    _add_revision_options(query)
    query.add_argument("--json", action="store_true")
    query.add_argument("--no-grid", action="store_true", help="不打印文本网格")
    query.set_defaults(func=_cmd_query)

    revise = subparsers.add_parser(
        "revise",
        aliases=["compare", "incremental"],
        help="应用检查点/地形修订并对照增量与全量结果",
    )
    _add_analysis_options(revise)
    _add_revision_options(revise)
    revise.add_argument("checkpoint_id", nargs="?", type=int)
    revise.add_argument("--json", action="store_true")
    revise.set_defaults(func=_cmd_revise)

    verify = subparsers.add_parser(
        "verify",
        aliases=["acceptance"],
        help="运行内嵌真值与增量等价验收",
    )
    verify.add_argument("--data", help="JSON 数据文件")
    verify.add_argument("--scan-angle-step", type=float, default=None)
    verify.add_argument("--scan-radial-step", type=float, default=None)
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
