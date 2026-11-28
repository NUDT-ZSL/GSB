"""本地命令行入口：一次运行产出全部固定输出文件。

在项目根目录执行 ``python3 main.py`` 或
``python3 -m hairkernel.cli`` 即可在 ``outputs/`` 下得到：

* ``sample_input.json``        固定种子样本（可重复装载）；
* ``step_snapshots.json``      每步全量发丝状态与判定；
* ``contour_metrics.json``     终态整体轮廓差异度量；
* ``tolerance_report.json``    达标/未达标清单（含实际值、目标值、上下界）；
* ``attribution_report.json``  贡献份额与可读归因；
* ``lookahead_report.json``    前瞻结论与参数允许区间；
* ``undo_redo_report.json``    回退再前进的局部重算一致性核验；
* ``run_summary.json``         运行元信息、越界拒绝与一致性结论。
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Dict, List

from .engine import HairEngine
from .lookahead import lookahead
from .matching import IncrementalEvaluator, full_evaluation
from .models import BusinessError, Project
from .reference import diff_values, evaluation_at
from .scenarios import reachable_project
from .samplegen import CANONICAL_SEED, SAMPLE_FILENAME, generate_project, save_project, load_project

OUTPUT_DIR = "outputs"
STEP_SNAPSHOTS_FILE = "step_snapshots.json"
CONTOUR_METRICS_FILE = "contour_metrics.json"
TOLERANCE_REPORT_FILE = "tolerance_report.json"
ATTRIBUTION_REPORT_FILE = "attribution_report.json"
LOOKAHEAD_REPORT_FILE = "lookahead_report.json"
UNDO_REDO_REPORT_FILE = "undo_redo_report.json"
RUN_SUMMARY_FILE = "run_summary.json"

LOOKAHEAD_STEP = 4
REACHABLE_LOOKAHEAD_STEP = 0
UNDO_REDO_STEP = 5


def write_json(path: str, payload: Any) -> None:
    """稳定字段顺序写 JSON，便于逐字段比对。"""

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def _snapshot_payload(
    project: Project, engine: HairEngine, step: int
) -> Dict[str, Any]:
    strands = engine.snapshot_at(step)
    evaluation = full_evaluation(project, strands)
    return {
        "step": step,
        "last_applied_op_index": None if step == 0 else project.operations[step - 1].index,
        "strands": [strand.to_dict() for strand in strands],
        "evaluation": evaluation,
    }


def _incremental_vs_reference(
    project: Project, engine: HairEngine, step: int
) -> Dict[str, Any]:
    """局部重算结果与从初始状态全量重算的逐字段差异。"""

    strands = engine.snapshot_at(step)
    incremental = {
        "step": step,
        "strands": [strand.to_dict() for strand in strands],
        "evaluation": full_evaluation(project, strands),
    }
    reference = evaluation_at(project, step)
    return {
        "step": step,
        "equal": incremental == reference,
        "field_differences": diff_values(incremental, reference),
    }


def run_demo(seed: int = CANONICAL_SEED, output_dir: str = OUTPUT_DIR) -> Dict[str, Any]:
    """执行完整离线核验流程并写出固定文件。"""

    os.makedirs(output_dir, exist_ok=True)
    sample_path = os.path.join(output_dir, SAMPLE_FILENAME)

    generated = generate_project(seed)
    save_project(generated, sample_path)
    project = load_project(sample_path)
    reload_again = load_project(sample_path)
    determinism_ok = project.to_dict() == reload_again.to_dict() == generated.to_dict()
    reachable_scenario = reachable_project()

    engine = HairEngine(project)
    snapshots: List[Dict[str, Any]] = [_snapshot_payload(project, engine, 0)]
    rejected: List[Dict[str, Any]] = []

    # 在可达派生样本的初始状态演示“已确定可达，只给结论不罗列区间”。
    reachable_lookahead = lookahead(
        reachable_scenario,
        list(reachable_scenario.strands),
        REACHABLE_LOOKAHEAD_STEP,
    )

    # 再推进到主检查点，输出需要收窄参数区间的前瞻。
    while engine.cursor < LOOKAHEAD_STEP:
        engine.step_forward()
        snapshots.append(_snapshot_payload(project, engine, engine.cursor))
    early_lookahead = lookahead(project, engine.strands, engine.cursor)

    # 继续执行，首个非法操作被拒绝并记录业务码，现场保持不变。
    while engine.cursor < len(project.operations):
        before = engine.strands
        try:
            engine.step_forward()
        except BusinessError as error:
            rejected.append(error.to_dict())
            after = engine.strands
            rejected[-1]["prior_state_preserved"] = before == after
            break
        snapshots.append(_snapshot_payload(project, engine, engine.cursor))

    final_step = engine.cursor
    final_strands = engine.strands
    final_evaluation = full_evaluation(project, final_strands)

    # 终态再次前瞻：此时已无剩余有效操作，结论应与终态判定一致。
    final_lookahead = lookahead(project, final_strands, final_step)

    # 回退到指定序号再前进，每步都与全量重算参考实现比对。
    checks: List[Dict[str, Any]] = []
    incremental_evaluator = IncrementalEvaluator(project)
    while engine.cursor > UNDO_REDO_STEP:
        undone = engine.undo()
        changed = [] if undone is None else [undone.strand_id]
        incremental = incremental_evaluator.evaluate(engine.strands, changed)
        reference = evaluation_at(project, engine.cursor)
        comparison_payload = {
            "step": engine.cursor,
            "strands": [strand.to_dict() for strand in engine.strands],
            "evaluation": {
                key: value
                for key, value in incremental.items()
                if key not in ("recomputed_strand_ids", "reused_strand_ids")
            },
        }
        checks.append(
            {
                "action": "undo",
                "op_index": None if undone is None else undone.index,
                "recomputed_strand_ids": incremental["recomputed_strand_ids"],
                "reused_strand_ids": incremental["reused_strand_ids"],
                "result": {
                    "step": engine.cursor,
                    "equal": comparison_payload == reference,
                    "field_differences": diff_values(comparison_payload, reference),
                },
            }
        )
    while engine.cursor < final_step:
        redone = engine.redo()
        changed = [] if redone is None else [redone.strand_id]
        incremental = incremental_evaluator.evaluate(engine.strands, changed)
        reference = evaluation_at(project, engine.cursor)
        comparison_payload = {
            "step": engine.cursor,
            "strands": [strand.to_dict() for strand in engine.strands],
            "evaluation": {
                key: value
                for key, value in incremental.items()
                if key not in ("recomputed_strand_ids", "reused_strand_ids")
            },
        }
        checks.append(
            {
                "action": "redo",
                "op_index": None if redone is None else redone.index,
                "recomputed_strand_ids": incremental["recomputed_strand_ids"],
                "reused_strand_ids": incremental["reused_strand_ids"],
                "result": {
                    "step": engine.cursor,
                    "equal": comparison_payload == reference,
                    "field_differences": diff_values(comparison_payload, reference),
                },
            }
        )

    undo_redo_payload = {
        "rollback_target_step": UNDO_REDO_STEP,
        "final_step": final_step,
        "checks": checks,
        "all_equal": all(item["result"]["equal"] for item in checks),
        "final_matches_reference": _incremental_vs_reference(
            project, engine, final_step
        ),
    }

    tolerance_payload = {
        "seed": seed,
        "step": final_step,
        "all_strands_passed": final_evaluation["all_strands_passed"],
        "passed_strand_ids": final_evaluation["passed_strand_ids"],
        "failed_strand_items": final_evaluation["failed_strand_items"],
        "strand_checks": final_evaluation["strand_checks"],
    }
    contour_payload = {
        "seed": seed,
        "step": final_step,
        **final_evaluation["contour"],
    }
    attribution_payload = {
        "seed": seed,
        "step": final_step,
        **final_evaluation["attribution"],
    }
    lookahead_payload = {
        "seed": seed,
        "reachable_checkpoint_step": REACHABLE_LOOKAHEAD_STEP,
        "reachable_lookahead": reachable_lookahead,
        "checkpoint_step": LOOKAHEAD_STEP,
        "early_lookahead": early_lookahead,
        "final_lookahead": final_lookahead,
    }

    payloads = {
        STEP_SNAPSHOTS_FILE: {
            "seed": seed,
            "valid_operation_count": final_step,
            "snapshots": snapshots,
        },
        CONTOUR_METRICS_FILE: contour_payload,
        TOLERANCE_REPORT_FILE: tolerance_payload,
        ATTRIBUTION_REPORT_FILE: attribution_payload,
        LOOKAHEAD_REPORT_FILE: lookahead_payload,
        UNDO_REDO_REPORT_FILE: undo_redo_payload,
    }
    for filename, payload in payloads.items():
        write_json(os.path.join(output_dir, filename), payload)

    summary = {
        "seed": seed,
        "sample_path": sample_path,
        "output_dir": os.path.abspath(output_dir),
        "files": sorted([SAMPLE_FILENAME, *payloads.keys()]),
        "deterministic_reload": determinism_ok,
        "valid_operations_executed": final_step,
        "rejected_operations": rejected,
        "final_all_strands_passed": final_evaluation["all_strands_passed"],
        "final_contour": {
            "area_difference_mm2": final_evaluation["contour"]["area_difference_mm2"],
            "max_point_offset_mm": final_evaluation["contour"]["max_point_offset_mm"],
        },
        "undo_redo_all_equal": undo_redo_payload["all_equal"],
        "final_matches_reference": undo_redo_payload["final_matches_reference"]["equal"],
        "reachable_lookahead_confirmed": reachable_lookahead["reachable"],
        "early_lookahead_reachable": early_lookahead["reachable"],
        "early_lookahead_corrected_plan_verifies": early_lookahead[
            "corrected_plan_verifies"
        ],
    }
    write_json(os.path.join(output_dir, RUN_SUMMARY_FILE), summary)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="离线发型造型推演内核：固定样本核验与输出生成"
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=CANONICAL_SEED,
        help=f"固定随机种子，默认规范样本 {CANONICAL_SEED}",
    )
    parser.add_argument(
        "--output-dir",
        default=OUTPUT_DIR,
        help=f"输出目录，默认 {OUTPUT_DIR}",
    )
    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    summary = run_demo(seed=args.seed, output_dir=args.output_dir)
    print("离线发型推演运行完成：")
    print(f"  输出目录：{summary['output_dir']}")
    print(f"  固定种子重复装载一致：{summary['deterministic_reload']}")
    print(f"  已执行有效操作数：{summary['valid_operations_executed']}")
    print(f"  拒绝越界操作：{len(summary['rejected_operations'])} 条")
    print(f"  撤销/重做与全量重算一致：{summary['undo_redo_all_equal']}")
    print(
        "  终态轮廓面积差/最大偏移："
        f"{summary['final_contour']['area_difference_mm2']}mm² / "
        f"{summary['final_contour']['max_point_offset_mm']}mm"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
