"""Command-line entry points and end-to-end benchmark demo."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .analysis import (
    analyze_model,
    compare_snapshots,
    snapshot_bytes,
    snapshot_digest,
    snapshot_from_analysis,
)
from .diagnostic import render_diagnostic
from .errors import BusinessError
from .generator import generate_benchmark, write_benchmark
from .incremental import apply_adjustments
from .model import AssemblyModel, load_model_data, load_model_path


DEFAULT_SEED = 20261205


def _write_json(path: str | Path, payload: Any) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _write_text(path: str | Path, payload: str) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as handle:
        handle.write(payload)


def _check(name: str, passed: bool, detail: str = "") -> Dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def _manual_fixture() -> Dict[str, Any]:
    return {
        "seed": 42,
        "root_id": "R",
        "gravity": [0.0, 0.0, -1.0],
        "components": [
            {
                "id": "R",
                "parent_id": None,
                "name": "根",
                "weight_kg": 10,
                "pose": {"position_m": [0, 0, 0], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [1, 1, 1], "center_m": [0, 0, 0]},
            },
            {
                "id": "A",
                "parent_id": "R",
                "name": "中间件A",
                "weight_kg": 2,
                "pose": {"position_m": [0, 0, 1], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [0.5, 0.5, 0.5], "center_m": [0, 0, 1]},
            },
            {
                "id": "A1",
                "parent_id": "A",
                "name": "后置部件A1",
                "weight_kg": 1,
                "pose": {"position_m": [0, 0, 1.5], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [0.3, 0.3, 0.3], "center_m": [0, 0, 1.5]},
            },
            {
                "id": "B",
                "parent_id": "R",
                "name": "另一分支B",
                "weight_kg": 2,
                "pose": {"position_m": [1, 0, 1], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [0.5, 0.5, 0.5], "center_m": [1, 0, 1]},
            },
        ],
        "support_contacts": [
            {
                "id": "SC-A",
                "child_id": "A",
                "parent_id": "R",
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 5,
            },
            {
                "id": "SC-A1",
                "child_id": "A1",
                "parent_id": "A",
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 5,
            },
            {
                "id": "SC-B",
                "child_id": "B",
                "parent_id": "R",
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 5,
            },
        ],
        "fasteners": [
            {
                "id": "FST-A-B",
                "part_a": "A",
                "part_b": "B",
                "face_a": "LEFT",
                "face_b": "RIGHT",
                "note": "手工冲突样本",
            }
        ],
        "disassembly_order": [
            {
                "step": 1,
                "component_id": "A",
                "action": "remove",
                "requires_removed": [],
            }
        ],
    }


def _manual_analysis_checks() -> List[Dict[str, Any]]:
    model = load_model_data(_manual_fixture(), "手工闭环/冲突样本")
    analysis = analyze_model(model)
    checks = [
        _check(
            "manual.supported_chain_closed",
            all(
                analysis["support"]["by_component"][item]["closed"]
                for item in ("R", "A", "A1", "B")
            ),
            "R-A-A1 与 R-B 支撑链应全部闭合",
        ),
        _check(
            "manual.cross_branch_conflict",
            analysis["connectivity"]["conflicts"][0]["component_pair"] == ["A", "B"]
            and analysis["connectivity"]["conflicts"][0]["fastener_ids"]
            == ["FST-A-B"],
            "跨分支 A-B 应归因到 FST-A-B",
        ),
        _check(
            "manual.removed_intermediate_blocks_descendant",
            analysis["reachability"]["by_component"]["A1"]["status"] == "blocked"
            and analysis["reachability"]["by_component"]["A1"]["blocking_source"][
                "component_id"
            ]
            == "A",
            "拆除 A 后沿 R>A>A1 路径，A1 应由 A 阻断",
        ),
        _check(
            "manual.sibling_still_accessible",
            analysis["reachability"]["by_component"]["B"]["status"] == "accessible",
            "拆除 A 不应阻断另一分支 B",
        ),
    ]
    return checks


def _business_error_checks(base_model: Mapping[str, Any]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    tests = [
        (
            "errors.E_REF_missing_parent",
            "E_REF",
            lambda data: data["components"][1].update({"parent_id": "MISSING"}),
        ),
        (
            "errors.E_POSE_nonpositive_weight",
            "E_POSE",
            lambda data: data["components"][1].update({"weight_kg": 0}),
        ),
        (
            "errors.E_POSE_nonfinite_pose",
            "E_POSE",
            lambda data: data["components"][1]["pose"].update(
                {"rotation_deg": [float("nan"), 0, 0]}
            ),
        ),
        (
            "errors.E_INPUT_dangling_fastener",
            "E_INPUT",
            lambda data: data["fasteners"][0].update({"part_b": "MISSING"}),
        ),
        (
            "errors.E_INPUT_dangling_support",
            "E_INPUT",
            lambda data: data["support_contacts"][0].update(
                {"parent_id": "MISSING"}
            ),
        ),
    ]
    for name, expected_code, mutate in tests:
        data = copy.deepcopy(base_model)
        mutate(data)
        try:
            load_model_data(data, name)
        except BusinessError as exc:
            checks.append(
                _check(name, exc.code == expected_code, f"实际返回 {exc.code}")
            )
        else:
            checks.append(_check(name, False, "错误数据未被拒绝装载"))
    return checks


def _truth_checks(
    benchmark: Mapping[str, Any],
    model: AssemblyModel,
    analysis: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    truth = benchmark["truth"]
    actual_dangling_ids = sorted(
        item["component_id"] for item in analysis["support"]["dangling"]
    )
    expected_dangling_ids = sorted(truth["dangling_component_ids"])
    broken_source_ids = sorted(
        {
            item["broken_component_id"]
            for item in analysis["support"]["dangling"]
        }
    )
    expected_source_ids = sorted(truth["dangling_source_ids"])

    dangling_contact_ok = all(
        item["support_contact_id"]
        == benchmark["defect_manifest"]["defects"][0]["support_contact_id"]
        for item in analysis["support"]["dangling"]
        if item["component_id"] == expected_source_ids[0]
    )

    actual_pairs = sorted(
        item["component_pair"] for item in analysis["connectivity"]["conflicts"]
    )
    expected_pairs = sorted(truth["conflict_pairs"])
    actual_fasteners = sorted(
        fastener_id
        for item in analysis["connectivity"]["conflicts"]
        for fastener_id in item["fastener_ids"]
    )
    expected_fasteners = sorted(truth["conflict_fastener_ids"])

    actual_reachability = {
        component_id: {
            "status": item["status"],
            "reachable": item["reachable"],
            "blocking_component_id": (
                item["blocking_source"]["component_id"]
                if item.get("blocking_source")
                else None
            ),
            "removal_step": (
                item["blocking_source"]["removal_step"]
                if item.get("blocking_source")
                else item.get("removal_step")
            ),
        }
        for component_id, item in analysis["reachability"]["by_component"].items()
    }
    expected_reachability = truth["reachability"]

    actual_fastener_ids = {fastener.id for fastener in model.fasteners}
    expected_gap_ids = {
        item["id"] for item in truth["missing_fasteners"]
    }
    missing_gap_absent = not (actual_fastener_ids & expected_gap_ids)

    return [
        _check(
            "truth.dangling_component_set",
            actual_dangling_ids == expected_dangling_ids,
            f"实际={actual_dangling_ids} 期望={expected_dangling_ids}",
        ),
        _check(
            "truth.dangling_source",
            broken_source_ids == expected_source_ids,
            f"实际={broken_source_ids} 期望={expected_source_ids}",
        ),
        _check(
            "truth.dangling_support_contact",
            dangling_contact_ok,
            "悬空源断开记录应指向生成器真值中的支撑接触编号",
        ),
        _check(
            "truth.conflict_pairs",
            actual_pairs == expected_pairs,
            f"实际={actual_pairs} 期望={expected_pairs}",
        ),
        _check(
            "truth.conflict_fastener_attribution",
            actual_fasteners == expected_fasteners,
            f"实际={actual_fasteners} 期望={expected_fasteners}",
        ),
        _check(
            "truth.fastener_gap_absent",
            missing_gap_absent,
            f"实际表已含漏项编号时失败: {actual_fastener_ids & expected_gap_ids}",
        ),
        _check(
            "truth.reachability",
            actual_reachability == expected_reachability,
            "逐部件可达性、阻断件与拆除步骤应与手工推演真值一致",
        ),
    ]


def _incremental_checks(
    model: AssemblyModel,
    baseline_analysis: Mapping[str, Any],
    incremental_result: Mapping[str, Any],
    benchmark: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    incremental = incremental_result["incremental_analysis"]
    comparison = incremental_result["comparison"]
    baseline_comparison = incremental_result["baseline_comparison"]
    expected_missing = benchmark["truth"]["missing_fasteners"][0]
    adjusted_fastener_ids = {
        item["id"] for item in incremental_result["adjusted_model"]["fasteners"]
    }
    return [
        _check(
            "incremental.only_affected_subset",
            incremental_result["recompute_scope"]["recomputed_component_ids"]
            and set(
                incremental_result["recompute_scope"]["recomputed_component_ids"]
            )
            != set(model.components),
            "重算范围应是受影响子树，而不是全树",
        ),
        _check(
            "incremental.equals_full_recompute",
            comparison["equal_to_full"]
            and comparison["difference_count"] == 0
            and not comparison["differences"],
            "增量与全量逐部件差异应为空",
        ),
        _check(
            "incremental.baseline_change_visible",
            baseline_comparison["changed"],
            "姿态修正后应与基线产生可见差异",
        ),
        _check(
            "incremental.pose_fix_closes_support",
            incremental["summary"]["dangling_count"] == 0,
            "修正 FRAME-FWD 姿态后悬空清单应为空",
        ),
        _check(
            "incremental.fastener_supplement_present",
            expected_missing["id"] in adjusted_fastener_ids,
            f"补录后应包含 {expected_missing['id']}",
        ),
        _check(
            "incremental.no_new_conflict",
            incremental["summary"]["conflict_pair_count"]
            == baseline_analysis["summary"]["conflict_pair_count"],
            "补录同支紧固件不应新增冲突对",
        ),
        _check(
            "incremental.reachability_unchanged",
            incremental["reachability"]
            == baseline_analysis["reachability"],
            "姿态与紧固件调整不应改变拆装可达性",
        ),
    ]


def run_selftest(
    seed: int = DEFAULT_SEED,
    out_dir: str | Path = "artifacts/demo",
) -> Dict[str, Any]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)

    benchmark = generate_benchmark(seed)
    write_benchmark(benchmark, output)
    model = load_model_data(benchmark["model"], str(output / "assembly_model.json"))
    analysis = analyze_model(model)
    _write_json(output / "analysis.json", analysis)
    _write_text(output / "diagnostic.txt", render_diagnostic(model, analysis))

    benchmark_second = generate_benchmark(seed)
    model_second = load_model_data(
        benchmark_second["model"], "第二次同种子模型"
    )
    analysis_second = analyze_model(model_second)
    snapshot_first = snapshot_from_analysis(analysis)
    snapshot_second = snapshot_from_analysis(analysis_second)
    _write_json(output / "snapshot_run1.json", snapshot_first)
    _write_json(output / "snapshot_run2.json", snapshot_second)
    determinism = compare_snapshots(snapshot_first, snapshot_second)
    model_bytes_equal = (
        json.dumps(
            benchmark["model"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        == json.dumps(
            benchmark_second["model"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    determinism_doc = {
        "seed": seed,
        "model_equal": model_bytes_equal,
        "snapshot_equal": determinism["equal"],
        "snapshot_difference_count": determinism["difference_count"],
        "snapshot_differences": determinism["differences"],
        "run1_sha256": snapshot_digest(snapshot_first),
        "run2_sha256": snapshot_digest(snapshot_second),
    }
    _write_json(output / "determinism.json", determinism_doc)

    adjustment = {
        "pose_adjustments": [
            {
                "component_id": "FRAME-FWD",
                "rotation_deg": [0.0, 0.0, 0.0],
            }
        ],
        "fastener_additions": [
            {
                "id": benchmark["truth"]["missing_fasteners"][0]["id"],
                "part_a": benchmark["truth"]["missing_fasteners"][0]["part_a"],
                "part_b": benchmark["truth"]["missing_fasteners"][0]["part_b"],
                "face_a": benchmark["truth"]["missing_fasteners"][0]["face_a"],
                "face_b": benchmark["truth"]["missing_fasteners"][0]["face_b"],
                "note": "补录基准漏项",
            }
        ],
    }
    _write_json(output / "adjustments.json", adjustment)
    incremental_result = apply_adjustments(model, adjustment, analysis)
    _write_json(output / "incremental_result.json", incremental_result)
    _write_json(output / "adjusted_model.json", incremental_result["adjusted_model"])
    adjusted_model = load_model_data(
        incremental_result["adjusted_model"], "调整后模型"
    )
    adjusted_analysis = analyze_model(adjusted_model)
    _write_text(
        output / "diagnostic_adjusted.txt",
        render_diagnostic(adjusted_model, adjusted_analysis),
    )

    checks = []
    checks.extend(_manual_analysis_checks())
    checks.extend(_business_error_checks(benchmark["model"]))
    checks.extend(_truth_checks(benchmark, model, analysis))
    checks.extend(
        _incremental_checks(model, analysis, incremental_result, benchmark)
    )
    checks.append(
        _check(
            "determinism.model_bytes",
            model_bytes_equal,
            "同种子两次生成的模型应逐字节一致",
        )
    )
    checks.append(
        _check(
            "determinism.snapshot",
            determinism["equal"] and determinism["difference_count"] == 0,
            "支撑链、悬空、冲突与可达性快照应完全一致",
        )
    )

    result = {
        "ok": all(item["passed"] for item in checks),
        "seed": seed,
        "checks": checks,
        "check_count": len(checks),
        "passed_count": sum(1 for item in checks if item["passed"]),
        "failed": [item for item in checks if not item["passed"]],
        "artifacts": {
            "model": str(output / "assembly_model.json"),
            "defect_manifest": str(output / "defect_manifest.json"),
            "analysis": str(output / "analysis.json"),
            "diagnostic": str(output / "diagnostic.txt"),
            "diagnostic_adjusted": str(output / "diagnostic_adjusted.txt"),
            "snapshot_run1": str(output / "snapshot_run1.json"),
            "snapshot_run2": str(output / "snapshot_run2.json"),
            "determinism": str(output / "determinism.json"),
            "adjustments": str(output / "adjustments.json"),
            "incremental_result": str(output / "incremental_result.json"),
            "adjusted_model": str(output / "adjusted_model.json"),
        },
    }
    _write_json(output / "selftest.json", result)
    return result


def command_generate(args: argparse.Namespace) -> int:
    benchmark = generate_benchmark(args.seed)
    paths = write_benchmark(benchmark, args.out)
    summary = {
        "ok": True,
        "seed": args.seed,
        "defect_count": benchmark["defect_manifest"]["defect_count"],
        "paths": paths,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def command_check(args: argparse.Namespace) -> int:
    model = load_model_path(args.input)
    analysis = analyze_model(model)
    if args.out:
        _write_json(args.out, analysis)
    print(
        json.dumps(
            {
                "ok": True,
                "seed": model.seed,
                "summary": analysis["summary"],
                "dangling": analysis["support"]["dangling"],
                "conflicts": analysis["connectivity"]["conflicts"],
                "blocked": analysis["reachability"]["blocked_components"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_diagnose(args: argparse.Namespace) -> int:
    model = load_model_path(args.input)
    analysis = analyze_model(model)
    text = render_diagnostic(model, analysis)
    if args.out:
        _write_text(args.out, text)
        print(
            json.dumps(
                {
                    "ok": True,
                    "diagnostic": str(args.out),
                    "summary": analysis["summary"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        sys.stdout.write(text)
    return 0


def command_incremental(args: argparse.Namespace) -> int:
    model = load_model_path(args.input)
    analysis = analyze_model(model)
    with open(args.adjustments, "r", encoding="utf-8") as handle:
        adjustments = json.load(handle)
    result = apply_adjustments(model, adjustments, analysis)
    _write_json(args.out, result)
    print(
        json.dumps(
            {
                "ok": True,
                "recomputed_component_ids": result["recompute_scope"][
                    "recomputed_component_ids"
                ],
                "incremental_summary": result["incremental_analysis"]["summary"],
                "comparison": result["comparison"],
                "baseline_comparison": {
                    "changed": result["baseline_comparison"]["changed"],
                    "difference_count": result["baseline_comparison"][
                        "difference_count"
                    ],
                },
                "output": args.out,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result["comparison"]["equal_to_full"] else 1


def command_selftest(args: argparse.Namespace) -> int:
    result = run_selftest(args.seed, args.out)
    print(
        json.dumps(
            {
                "ok": result["ok"],
                "seed": result["seed"],
                "checks": f"{result['passed_count']}/{result['check_count']}",
                "failed": result["failed"],
                "selftest": str(Path(args.out) / "selftest.json"),
                "diagnostic": str(Path(args.out) / "diagnostic.txt"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result["ok"] else 1


def command_demo(args: argparse.Namespace) -> int:
    result = run_selftest(args.seed, args.out)
    print("航空装配检修核验演示")
    print(f"种子: {args.seed}")
    print(f"输出目录: {args.out}")
    print(
        f"自检: {result['passed_count']}/{result['check_count']} "
        f"{'通过' if result['ok'] else '失败'}"
    )
    print(f"诊断视图: {Path(args.out) / 'diagnostic.txt'}")
    print(f"增量对照: {Path(args.out) / 'incremental_result.json'}")
    print(f"缺陷清单: {Path(args.out) / 'defect_manifest.json'}")
    if result["failed"]:
        for item in result["failed"]:
            print(f"失败项 {item['name']}: {item['detail']}")
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="航空装配支撑链、连通冲突与检修可达性核验程序"
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="按固定种子生成基准样本")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--out", default="artifacts/demo")
    generate.set_defaults(handler=command_generate)

    check = subparsers.add_parser("check", help="校验并全量分析已有模型")
    check.add_argument("--input", required=True)
    check.add_argument("--out")
    check.set_defaults(handler=command_check)

    diagnose = subparsers.add_parser("diagnose", help="输出文本诊断视图")
    diagnose.add_argument("--input", required=True)
    diagnose.add_argument("--out")
    diagnose.set_defaults(handler=command_diagnose)

    incremental = subparsers.add_parser(
        "incremental", help="应用姿态/紧固件调整并做增量与全量对照"
    )
    incremental.add_argument("--input", required=True)
    incremental.add_argument("--adjustments", required=True)
    incremental.add_argument("--out", default="artifacts/incremental_result.json")
    incremental.set_defaults(handler=command_incremental)

    selftest = subparsers.add_parser(
        "selftest", help="双运行确定性、真值、错误码和增量闭环自检"
    )
    selftest.add_argument("--seed", type=int, default=DEFAULT_SEED)
    selftest.add_argument("--out", default="artifacts/demo")
    selftest.set_defaults(handler=command_selftest)

    demo = subparsers.add_parser("demo", help="生成样本并完成全部核验")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--out", default="artifacts/demo")
    demo.set_defaults(handler=command_demo)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = argparse.Namespace(
            command="demo",
            seed=DEFAULT_SEED,
            out="artifacts/demo",
            handler=command_demo,
        )
    try:
        return int(args.handler(args))
    except BusinessError as exc:
        print(
            json.dumps(
                {"ok": False, "error": exc.to_dict()},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "E_INPUT",
                        "message": str(exc),
                        "issues": [],
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
