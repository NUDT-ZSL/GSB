"""Command-line entry points for generation, analysis and recomputation."""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

from .engine import GeologicalEngine
from .render import write_views
from .scenario import CANONICAL_SEED, generate_dataset


def _load_json(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def _write_json(path: str | Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    path.write_text(text, encoding="utf-8")


def _resolve_edits(edit_args: list[str]) -> list[dict[str, Any]]:
    edits: list[dict[str, Any]] = []
    for raw in edit_args:
        try:
            candidate = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid --edit JSON: {raw}: {error}") from error
        if not isinstance(candidate, dict):
            raise ValueError("--edit must be a JSON object")
        edits.append(candidate)
    return edits


def apply_edit(dataset: dict[str, Any], edit: dict[str, Any]) -> dict[str, Any]:
    """Apply a player edit and return a deep-copied dataset."""

    result = copy.deepcopy(dataset)
    edit_type = str(edit.get("type", ""))
    if edit_type == "move_hole":
        hole_id = str(edit.get("hole_id", ""))
        hole = next((item for item in result.get("boreholes", []) if item.get("hole_id") == hole_id), None)
        if hole is None:
            raise ValueError(f"move_hole: unknown hole {hole_id}")
        hole["x"] = round(float(edit["x"]), 3)
        hole["y"] = round(float(edit["y"]), 3)
        return result
    if edit_type == "edit_litho":
        hole_id = str(edit.get("hole_id", ""))
        raw_index = int(edit.get("raw_index"))
        litho = str(edit.get("litho", ""))
        hole = next((item for item in result.get("boreholes", []) if item.get("hole_id") == hole_id), None)
        if hole is None:
            raise ValueError(f"edit_litho: unknown hole {hole_id}")
        layer = next(
            (item for item in hole.get("raw_layers", []) if int(item.get("raw_index", -1)) == raw_index),
            None,
        )
        if layer is None:
            raise ValueError(f"edit_litho: unknown raw layer {hole_id}-{raw_index}")
        layer["litho"] = litho
        return result
    if edit_type == "edit_depth":
        hole_id = str(edit.get("hole_id", ""))
        raw_index = int(edit.get("raw_index"))
        hole = next((item for item in result.get("boreholes", []) if item.get("hole_id") == hole_id), None)
        if hole is None:
            raise ValueError(f"edit_depth: unknown hole {hole_id}")
        layer = next(
            (item for item in hole.get("raw_layers", []) if int(item.get("raw_index", -1)) == raw_index),
            None,
        )
        if layer is None:
            raise ValueError(f"edit_depth: unknown raw layer {hole_id}-{raw_index}")
        if "top" in edit:
            layer["top"] = round(float(edit["top"]), 3)
        if "bottom" in edit:
            layer["bottom"] = round(float(edit["bottom"]), 3)
        return result
    if edit_type == "set_parameter":
        parameter = str(edit.get("name", ""))
        if parameter not in {
            "overlap_threshold",
            "depth_tolerance",
            "adjacency_radius",
            "wedge_area_eps",
            "score_litho_weight",
            "score_overlap_weight",
        }:
            raise ValueError(f"set_parameter: unknown parameter {parameter}")
        result.setdefault("parameters", {})[parameter] = float(edit["value"])
        return result
    raise ValueError(f"unsupported edit type {edit_type!r}")


def _command_generate(args: argparse.Namespace) -> int:
    dataset = generate_dataset(args.seed, with_anomalies=not args.clean)
    _write_json(args.output, dataset)
    print(f"generated {len(dataset['boreholes'])} boreholes -> {args.output}")
    return 0


def _command_analyze(args: argparse.Namespace) -> int:
    dataset = _load_json(args.dataset)
    engine = GeologicalEngine(dataset)
    report = engine.run()
    _write_json(args.out, report)
    if args.state_out:
        _write_json(args.state_out, engine.state())
    if args.view_dir:
        write_views(
            report,
            dataset,
            args.view_dir,
            args.prefix,
            views=tuple(args.views),
            include_png=not args.no_png,
        )
    summary = report["summary"]
    print(
        f"analyzed {summary['borehole_count']} boreholes: "
        f"{summary['polygon_count']} polygons, {summary['connected_units']} units, "
        f"{len(summary['self_intersecting_polygons'])} self-intersections -> {args.out}"
    )
    return 0


def _command_incremental(args: argparse.Namespace) -> int:
    baseline_state = _load_json(args.baseline_state) if args.baseline_state else None
    if baseline_state is not None:
        baseline = GeologicalEngine.from_state(baseline_state)
        baseline_dataset = baseline.dataset
    elif args.baseline_dataset:
        baseline_dataset = _load_json(args.baseline_dataset)
        baseline = GeologicalEngine(baseline_dataset)
        baseline.run()
    else:
        raise ValueError("incremental requires --baseline-state or --baseline-dataset")

    edits = _resolve_edits(args.edit)
    if args.dataset:
        edited_dataset = _load_json(args.dataset)
    else:
        edited_dataset = copy.deepcopy(baseline_dataset)
        for edit in edits:
            edited_dataset = apply_edit(edited_dataset, edit)
    edit_metadata: dict[str, Any] | None
    if len(edits) == 1:
        edit_metadata = edits[0]
    elif edits:
        edit_metadata = {"type": "batch", "edits": edits}
    else:
        edit_metadata = {"type": "dataset_replacement"}

    report = baseline.incremental_analyze(edited_dataset, edit_metadata)
    _write_json(args.out, report)
    if args.view_dir:
        write_views(
            report,
            edited_dataset,
            args.view_dir,
            args.prefix,
            views=tuple(args.views),
            include_png=not args.no_png,
        )
    incremental = report["incremental"]
    print(
        f"incremental affected {len(incremental['affected_pairs'])} pair(s), "
        f"reused {len(incremental['reused_pairs'])} pair(s), "
        f"consistent={incremental['consistent']} -> {args.out}"
    )
    return 0


def _demo_edits() -> list[dict[str, Any]]:
    return [
        {
            "type": "edit_litho",
            "hole_id": "BH04",
            "raw_index": 5,
            "litho": "SH",
        },
        {
            "type": "move_hole",
            "hole_id": "BH08",
            "x": 720.0,
            "y": 12.0,
        },
    ]


def _command_demo(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dataset = generate_dataset(args.seed, with_anomalies=True)
    sample_path = out_dir / "sample_dataset.json"
    _write_json(sample_path, dataset)
    baseline_engine = GeologicalEngine(dataset)
    report = baseline_engine.run()
    _write_json(out_dir / "full_report.json", report)
    _write_json(out_dir / "baseline_state.json", baseline_engine.state())
    write_views(report, dataset, out_dir, "baseline", include_png=True)

    results: list[dict[str, Any]] = []
    for index, edit in enumerate(_demo_edits(), start=1):
        edited_dataset = apply_edit(dataset, edit)
        incremental_report = baseline_engine.incremental_analyze(edited_dataset, edit)
        _write_json(out_dir / f"incremental_{index}_report.json", incremental_report)
        write_views(
            incremental_report,
            edited_dataset,
            out_dir,
            f"incremental_{index}",
            include_png=True,
        )
        incremental = incremental_report["incremental"]
        results.append(
            {
                "edit": edit,
                "consistent": incremental["consistent"],
                "affected_pairs": incremental["affected_pairs"],
                "reused_pairs": incremental["reused_pairs"],
                "differences": incremental["differences"],
            }
        )
    summary = {
        "seed": args.seed,
        "results": results,
        "baseline": {
            "polygons": report["summary"]["polygon_count"],
            "connected_units": report["summary"]["connected_units"],
            "self_intersecting_polygons": report["summary"]["self_intersecting_polygons"],
        },
    }
    _write_json(out_dir / "incremental_summary.json", summary)
    print(f"demo artifacts written to {out_dir}")
    return 0


def _build_verification(seed: int) -> dict[str, Any]:
    dataset = generate_dataset(seed, with_anomalies=True)
    baseline_engine = GeologicalEngine(dataset)
    report = baseline_engine.run()
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: Any) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    bh01 = next(column for column in report["standardized_columns"] if column["hole_id"] == "BH01")
    bh01_merged = next(layer for layer in bh01["layers"] if layer["layer_id"] == "BH01-04")
    add("BH01 同岩性相邻层已合并", bh01_merged["source_raw_indices"] == [5, 6], bh01_merged)

    codes = {issue["code"] for issue in report["diagnostic_issues"]}
    quarantined = report["summary"]["quarantined_holes"]
    add("BH09 深度倒挂被隔离", "BH09" in quarantined and "E1001_DEPTH_INVERTED" in codes, "E1001_DEPTH_INVERTED")
    add("BH10 坐标重合被隔离", "BH10" in quarantined and "E1003_DUPLICATE_COORDS" in codes, "E1003_DUPLICATE_COORDS")
    bh11 = next(column for column in report["standardized_columns"] if column["hole_id"] == "BH11")
    add("BH11 孤立单孔仅输出地层柱", bh11["isolated"] and bool(bh11["layers"]), {"isolated": True, "layers": len(bh11["layers"])})
    add("BH02 未登记岩性层被剔除且钻孔保留", "E1002_LITHO_UNREGISTERED" in codes, "未登记岩性事件存在")

    rejected = sum(len(match["rejected_candidates"]) for match in report["layer_matches"])
    add(
        "层位匹配产生分数且被拒候选保留原因",
        bool(report["layer_matches"]) and rejected > 0,
        {"matches": len(report["layer_matches"]), "rejected_events": rejected},
    )
    add(
        "剖面多边形整体无自相交",
        not report["summary"]["self_intersecting_polygons"],
        {"self_intersecting": report["summary"]["self_intersecting_polygons"]},
    )
    add(
        "尖灭楔形均有保留/丢弃判定与面积记录",
        all(wedge["status"] in {"KEPT", "DISCARDED"} and wedge["area"] is not None for wedge in report["wedges"]),
        [
            {"wedge_id": wedge["wedge_id"], "status": wedge["status"], "area": wedge["area"]}
            for wedge in report["wedges"]
        ],
    )
    node_count = sum(
        len(unit["polygon_ids"]) + len(unit["wedge_ids"])
        for unit in report["connected_units"]
    )
    expected_nodes = len(report["polygons"]) + report["summary"]["wedge_kept"]
    add(
        "全部有效多边形/楔形恰好归入一个连通单元",
        node_count == expected_nodes,
        {"unit_nodes": node_count, "expected_nodes": expected_nodes},
    )
    pair = next(item for item in report["pair_validations"] if item["pair"] == ["BH04", "BH05"])
    depth_breaks = [item for item in pair["breaks"] if item["code"] == "W4002_BREAK_DEPTH"]
    add(
        "BH04-BH05 断层错位被定位且量化",
        len(depth_breaks) == 4,
        [item["message"] for item in depth_breaks],
    )

    incremental_results = []
    for edit in _demo_edits():
        edited_dataset = apply_edit(dataset, edit)
        incremental_report = baseline_engine.incremental_analyze(edited_dataset, edit)
        incremental_results.append(
            {
                "edit": edit,
                "consistent": incremental_report["incremental"]["consistent"],
                "affected_pairs": incremental_report["incremental"]["affected_pairs"],
            }
        )
    add(
        "增量重算与全量逐单元完全相同",
        all(item["consistent"] for item in incremental_results),
        incremental_results,
    )
    passed = all(check["passed"] for check in checks)
    return {
        "passed": passed,
        "summary": {
            "total_checks": len(checks),
            "passed_checks": sum(1 for check in checks if check["passed"]),
            "failed_checks": [check["name"] for check in checks if not check["passed"]],
        },
        "checks": checks,
    }


def _command_verify(args: argparse.Namespace) -> int:
    result = _build_verification(args.seed)
    _write_json(args.out, result)
    print(
        f"verification {'passed' if result['passed'] else 'failed'}: "
        f"{result['summary']['passed_checks']}/{result['summary']['total_checks']} -> {args.out}"
    )
    return 0 if result["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="geo-section",
        description="Deterministic geological section analysis (standard library only)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a seeded borehole dataset")
    generate.add_argument("--seed", type=int, default=CANONICAL_SEED)
    generate.add_argument("--output", "-o", required=True)
    generate.add_argument("--clean", action="store_true", help="omit the deliberate input anomalies")
    generate.set_defaults(func=_command_generate)

    analyze = subparsers.add_parser("analyze", help="run full analysis")
    analyze.add_argument("--dataset", required=True)
    analyze.add_argument("--out", "-o", required=True)
    analyze.add_argument("--view-dir")
    analyze.add_argument("--prefix", default="baseline")
    analyze.add_argument("--views", nargs="+", choices=("column", "section", "unit"), default=["column", "section", "unit"])
    analyze.add_argument("--no-png", action="store_true")
    analyze.add_argument("--state-out")
    analyze.set_defaults(func=_command_analyze)

    incremental = subparsers.add_parser("incremental", help="recompute affected pairs and compare to full")
    incremental.add_argument("--dataset", help="edited dataset; when omitted, edits are applied to baseline")
    incremental.add_argument("--baseline-state")
    incremental.add_argument("--baseline-dataset")
    incremental.add_argument("--edit", action="append", default=[], help="JSON edit object; repeatable")
    incremental.add_argument("--out", "-o", required=True)
    incremental.add_argument("--view-dir")
    incremental.add_argument("--prefix", default="incremental")
    incremental.add_argument("--views", nargs="+", choices=("column", "section", "unit"), default=["column", "section", "unit"])
    incremental.add_argument("--no-png", action="store_true")
    incremental.set_defaults(func=_command_incremental)

    demo = subparsers.add_parser("demo", help="write the canonical full/incremental demo")
    demo.add_argument("--seed", type=int, default=CANONICAL_SEED)
    demo.add_argument("--out-dir", default="artifacts/demo")
    demo.set_defaults(func=_command_demo)

    verify = subparsers.add_parser("verify", help="run the acceptance invariant checks")
    verify.add_argument("--seed", type=int, default=CANONICAL_SEED)
    verify.add_argument("--out", default="artifacts/smoke/verification.json")
    verify.set_defaults(func=_command_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, KeyError, TypeError, AssertionError) as error:
        print(f"geo-section: error: {error}", file=sys.stderr)
        return 2


__all__ = ["apply_edit", "build_parser", "main"]

