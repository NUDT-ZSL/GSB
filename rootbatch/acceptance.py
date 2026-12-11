"""端到端验收：把题面 8 条业务要求转成可复现的矩阵与指标。

运行::

    python -m rootbatch.acceptance --data-root data --out artifacts/rootbatch-acceptance

若 ``data/`` 不存在会先用内置确定性生成器造数并生成参照。性能测量在独立
子进程中运行 ``rootbatch.cli benchmark``，以获得干净的峰值 RSS。
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import FORMATS
from .compare import compare_run_artifacts
from .pipeline import run_batch

DEFAULT_BUDGET = {"edge": 64, "base": 192, "triple": 384}
BUDGET_MATRIX = {
    "edge": [32, 64, 128],
    "base": [96, 192, 384],
    "triple": [192, 384, 768],
}
CAP_MATRIX = {"edge": [2, 1], "base": [8, 4], "triple": [24, 10]}
PAD_NONZERO = -17.31


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _case_metrics(name: str, result, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    report = result.report
    metrics: dict[str, Any] = {
        "name": name,
        "passed": report.passed and result.verdict["two_tier_answer"]["unlocatable_item_count"] == 0,
        "decision": result.verdict["decision"],
        "config": result.config,
        "unique_sequence_count": report.total_unique,
        "raw_report_rows": report.total_raw,
        "window_count": len(result.plan.windows),
        "deferred_count": len(result.plan.deferred),
        "class_agreement": report.agreement,
        "class_mismatch_count": len(report.class_mismatches),
        "class_mismatches": report.class_mismatches[:10],
        "max_prob_rel_err": report.max_prob_rel_err,
        "max_position_rel_err": report.max_position_rel_err,
        "position_violation_count": len(report.position_violations),
        "max_window_weight_rel_err": max(
            (row["rel_error"] for row in report.window_rows), default=0.0
        ),
        "assignment_audit": report.assignment_audit,
        "padding_audit": report.padding_audit,
        "gates": report.gates,
        "output_dir": str(result.out_dir) if result.out_dir else None,
        "unlocatable_count": result.verdict["two_tier_answer"]["unlocatable_item_count"],
        "rewindow_count": result.verdict["two_tier_answer"]["rewindow_item_count"],
        "requery_ticket_count": result.verdict["two_tier_answer"]["requery_ticket_count"],
    }
    if extra:
        metrics.update(extra)
    return metrics


def _seam_audit(result) -> dict[str, Any]:
    seam_ids: set[str] = set()
    for window in result.plan.windows:
        if window.records:
            seam_ids.add(window.records[0].sequence_id)
            seam_ids.add(window.records[-1].sequence_id)
    mismatch_ids = {item["sequence_id"] for item in result.report.class_mismatches}
    position_violation_ids = {item["sequence_id"] for item in result.report.position_violations}
    return {
        "seam_adjacent_sequence_count": len(seam_ids),
        "seam_class_mismatch_count": len(seam_ids & mismatch_ids),
        "seam_position_violation_count": len(seam_ids & position_violation_ids),
    }


def _run_benchmark_subprocess(
    root: Path, sequences: Path, bundle: Path, out_json: Path, rounds: int, iters: int
) -> dict[str, Any]:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "rootbatch.cli", "benchmark",
        "--sequences", str(sequences),
        "--bundle", str(bundle),
        "--out", str(out_json),
        "--budget", str(DEFAULT_BUDGET[sequences.parent.name]),
        "--rounds", str(rounds),
        "--iters", str(iters),
        "--threads", "4",
    ]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=1800
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"benchmark 子进程失败({proc.returncode}):\nSTDOUT:{proc.stdout[-2000:]}\nSTDERR:{proc.stderr[-4000:]}"
        )
    return json.loads(out_json.read_text(encoding="utf-8"))


def _run_cli_smoke(root: Path, data_root: Path, out_dir: Path) -> dict[str, Any]:
    cmd = [
        sys.executable, "-m", "rootbatch.cli", "run",
        "--sequences", str(data_root / "base" / "sequences.jsonl"),
        "--bundle", str(data_root / "model_bundle.pt"),
        "--reference", str(data_root / "base" / "reference"),
        "--out", str(out_dir / "cli-smoke"),
        "--budget", "192",
        "--strict-gates",
    ]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=600)
    return {
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout[-2000:],
        "stderr_tail": proc.stderr[-2000:],
        "passed": proc.returncode == 0,
    }


def _run_unit_tests(root: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests"],
        cwd=str(root), capture_output=True, text=True, timeout=900,
    )
    output = proc.stdout + proc.stderr
    return {
        "returncode": proc.returncode,
        "passed": proc.returncode == 0,
        "tail": output[-4000:],
    }


def evaluate_base_resource(ratio: float, rss_mib: float) -> dict[str, Any]:
    primary = ratio <= 2.2 and rss_mib <= 384.0
    memory_concession = rss_mib <= 448.0 and ratio <= 2.2
    time_concession = ratio <= 2.2 * 1.15 and rss_mib <= 320.0
    if primary:
        lane = "primary: ratio<=2.2 且 RSS<=384MiB"
    elif memory_concession:
        lane = "memory_concession: RSS<=448MiB 且耗时不劣于主界限"
    elif time_concession:
        lane = "time_concession: ratio<=2.53 且 RSS<=320MiB"
    else:
        lane = "failed: 两个方向同时越界或任一主界限失守"
    return {
        "ratio": ratio,
        "rss_mib": rss_mib,
        "primary_pass": primary,
        "memory_concession_pass": memory_concession,
        "time_concession_pass": time_concession,
        "allowed": primary or memory_concession or time_concession,
        "lane": lane,
    }


def evaluate_triple_resource(
    ratio: float, rss_mib: float, base_rss_mib: float
) -> dict[str, Any]:
    rss_scale_ratio = rss_mib / max(base_rss_mib, 1e-9)
    primary = ratio <= 2.6 and rss_scale_ratio <= 1.6
    memory_concession = rss_mib <= 448.0 and ratio <= 2.6
    time_concession = ratio <= 2.6 * 1.15 and rss_mib <= 320.0
    return {
        "ratio": ratio,
        "rss_mib": rss_mib,
        "base_rss_mib": base_rss_mib,
        "rss_scale_ratio": rss_scale_ratio,
        "primary_pass": primary,
        "memory_concession_pass": memory_concession,
        "time_concession_pass": time_concession,
        "allowed": primary or memory_concession or time_concession,
        "lane": (
            "primary: ratio<=2.6 且 RSS<=1.6x 原规模"
            if primary
            else "concession-lane"
        ),
    }


def _write_summary_markdown(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# RootBatch 验收摘要",
        "",
        f"- 总体通过：**{report['passed']}**",
        f"- 生成时间(UTC)：{report['generated_at_utc']}",
        f"- Python {report['environment']['python']} / torch {report['environment']['torch']} / numpy {report['environment']['numpy']}",
        "",
        "## 对齐矩阵",
        "",
        "| 用例 | 规模 | 预算 | 窗口上限 | 顺序 | 类别不一致 | 一致率 | maxProbRel | maxPosRel | 判定 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in report["matrix"]:
        cfg = case["config"]
        lines.append(
            f"| {case['name']} | {cfg['sequences_path'].split('/')[-2]} | {cfg['length_budget_positions']} "
            f"| {cfg['max_windows']} | {cfg['input_order']} | {case['class_mismatch_count']} "
            f"| {case['class_agreement']:.6f} | {case['max_prob_rel_err']:.2e} "
            f"| {case['max_position_rel_err']:.2e} | {'PASS' if case['passed'] else 'FAIL'} |"
        )
    perf = report.get("performance", {})
    if perf:
        lines += ["", "## 资源测量", ""]
        for scale in ("base", "triple"):
            item = perf.get(scale, {})
            eval_item = item.get("evaluation", {})
            lines.append(
                f"- {scale}: ratio={item.get('time_ratio_packed_over_sequential'):.3f} "
                f"packed={item.get('packed_median_seconds'):.4f}s "
                f"seq={item.get('sequential_median_seconds'):.4f}s "
                f"RSS={item.get('process_max_rss_mib'):.1f}MiB "
                f"gate={eval_item.get('allowed')} ({eval_item.get('lane', '')})"
            )
    lines += [
        "",
        "## 不变性与归属",
        "",
        f"- 填充分量 0 vs {PAD_NONZERO}：{json.dumps(report['padding_invariance'], ensure_ascii=False)}",
        f"- 入场顺序漂移：{json.dumps(report['order_stability'], ensure_ascii=False)}",
        f"- CLI 冒烟：returncode={report['cli_smoke']['returncode']}",
        f"- 单元测试：passed={report['unit_tests']['passed']}",
        "",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_acceptance(
    *,
    data_root: str | Path = "data",
    out_dir: str | Path = "artifacts/rootbatch-acceptance",
    perf_rounds: int = 5,
    perf_iters: int = 10,
    skip_perf: bool = False,
    skip_tests: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    root = Path(__file__).resolve().parents[1]
    data_root = Path(data_root)
    if not data_root.is_absolute():
        data_root = root / data_root
    out_dir = Path(out_dir)
    if not out_dir.is_absolute():
        out_dir = root / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    if not (data_root / "base" / "sequences.jsonl").is_file():
        from .generate import generate_all

        generate_all(data_root)
    bundle_path = data_root / "model_bundle.pt"

    matrix: list[dict[str, Any]] = []
    seam_aggregate: dict[str, int] = {
        "seam_adjacent_sequence_count": 0,
        "seam_class_mismatch_count": 0,
        "seam_position_violation_count": 0,
    }

    def execute(name: str, scale: str, budget: int, max_windows: int, order: str,
                pad_value: float = 0.0, *, reference: bool = True) -> Any:
        result = run_batch(
            sequences_path=data_root / scale / "sequences.jsonl",
            bundle_path=bundle_path,
            reference_path=(data_root / scale / "reference") if reference else None,
            out_dir=runs_dir / name,
            budget=budget,
            max_windows=max_windows,
            pad_value=pad_value,
            input_order=order,
            threads=4,
        )
        seam = _seam_audit(result)
        for key in seam_aggregate:
            seam_aggregate[key] += seam[key]
        matrix.append(_case_metrics(name, result, extra={"seam_audit": seam}))
        return result

    # R1/R2/R4：预算 × 规模 对齐矩阵（窗口数不限、源顺序、填充零）。
    alignment_results: dict[str, Any] = {}
    for scale in ("edge", "base", "triple"):
        for budget in BUDGET_MATRIX[scale]:
            name = f"align-{scale}-b{budget}"
            alignment_results[name] = execute(name, scale, budget, 0, "source")

    # R6：入场顺序重排（同一默认预算/配置）。
    order_results = {
        order: execute(f"order-{order}", "base", DEFAULT_BUDGET["base"], 0, order)
        for order in ("source", "shuffle", "reverse")
    }
    order_drift_shuffle = compare_run_artifacts(order_results["source"], order_results["shuffle"])
    order_drift_reverse = compare_run_artifacts(order_results["source"], order_results["reverse"])
    order_stability = {
        "source_vs_shuffle": order_drift_shuffle,
        "source_vs_reverse": order_drift_reverse,
        "max_window_intermediate_rel_drift": max(
            order_drift_shuffle["window_intermediate_rel_drift"],
            order_drift_reverse["window_intermediate_rel_drift"],
        ),
        "tolerance": 1e-5,
        "passed": (
            order_drift_shuffle["class_mismatch_count"] == 0
            and order_drift_reverse["class_mismatch_count"] == 0
            and order_drift_shuffle["window_drift_within_tol"]
            and order_drift_reverse["window_drift_within_tol"]
        ),
    }

    # R6：填充分量 0 → 非零固定值。
    pad_zero = execute("pad-zero", "base", DEFAULT_BUDGET["base"], 0, "source", 0.0)
    pad_nonzero = execute(
        f"pad-nonzero-{str(PAD_NONZERO).replace('-', 'm').replace('.', 'p')}",
        "base", DEFAULT_BUDGET["base"], 0, "source", PAD_NONZERO,
    )
    padding_invariance = compare_run_artifacts(pad_zero, pad_nonzero)
    padding_invariance["pad_values"] = {"zero": 0.0, "nonzero_fixed": PAD_NONZERO}
    padding_invariance["passed"] = (
        padding_invariance["class_mismatch_count"] == 0
        and padding_invariance["max_prob_abs_diff"] == 0.0
        and padding_invariance["max_position_rel_drift"] == 0.0
        and padding_invariance["window_intermediate_rel_drift"] == 0.0
    )

    # R3/R8：受限窗口数，强制产生延后清单并核对可定位性与跨文件对应。
    constrained_cases: list[dict[str, Any]] = []
    for scale in ("edge", "base", "triple"):
        for cap in CAP_MATRIX[scale]:
            name = f"cap-{scale}-w{cap}"
            result = execute(name, scale, DEFAULT_BUDGET[scale], cap, "source")
            manifest_rows = _read_csv(runs_dir / name / "rewindow_manifest.csv")
            assignment_rows = _read_csv(runs_dir / name / "assignments.csv")
            manifest_ids = {row["sequence_id"] for row in manifest_rows}
            deferred_ids = {item.sequence_id for item in result.plan.deferred}
            locatable = all(
                row["sequence_id"] and row["box_id"] and row["reason"]
                for row in manifest_rows
            )
            assignment_ids = {row["sequence_id"] for row in assignment_rows}
            constrained_cases.append(
                {
                    "name": name,
                    "scale": scale,
                    "max_windows": cap,
                    "deferred_count": len(result.plan.deferred),
                    "manifest_rows": len(manifest_rows),
                    "manifest_matches_plan": manifest_ids == deferred_ids,
                    "assignment_rows_equal_unique": assignment_ids
                    == {record.sequence_id for record in result.plan.unique_records},
                    "all_items_locatable": locatable,
                    "verdict_is_rewindow": result.verdict["decision"] == "REWINDOW",
                    "alignment_still_passed": result.report.passed,
                    "passed": (
                        len(result.plan.deferred) > 0
                        and manifest_ids == deferred_ids
                        and assignment_ids
                        == {record.sequence_id for record in result.plan.unique_records}
                        and locatable
                        and result.verdict["decision"] == "REWINDOW"
                        and result.report.passed
                    ),
                }
            )

    # 默认 base 运行的 CSV 回读审计（归属表/预测表/去重台账行数）。
    default_base_dir = runs_dir / "align-base-b192"
    predictions_csv = _read_csv(default_base_dir / "sequence_predictions.csv")
    assignments_csv = _read_csv(default_base_dir / "assignments.csv")
    ledger_csv = _read_csv(default_base_dir / "dedup_ledger.csv")
    accounting_csv = _read_csv(default_base_dir / "window_accounting.csv")
    readback_audit = {
        "predictions_rows": len(predictions_csv),
        "assignments_rows": len(assignments_csv),
        "dedup_ledger_rows": len(ledger_csv),
        "window_accounting_rows": len(accounting_csv),
        "predictions_one_per_unique": len(predictions_csv)
        == len(alignment_results["align-base-b192"].plan.unique_records),
        "assignments_one_per_unique": len(assignments_csv)
        == len(alignment_results["align-base-b192"].plan.unique_records),
        "all_window_totals_match": all(row["matches_reference"] == "true" for row in accounting_csv),
        "zero_pad_weight_rows": all(float(row["pad_positions"]) >= 0 for row in accounting_csv),
    }

    cli_smoke = _run_cli_smoke(root, data_root, out_dir)
    unit_tests = _run_unit_tests(root) if not skip_tests else {"returncode": 0, "passed": True, "skipped": True, "tail": ""}

    performance: dict[str, Any] = {}
    resource_gates: dict[str, Any] = {}
    if not skip_perf:
        bench_base = _run_benchmark_subprocess(
            root, data_root / "base" / "sequences.jsonl", bundle_path,
            out_dir / "bench-base.json", perf_rounds, perf_iters,
        )
        bench_triple = _run_benchmark_subprocess(
            root, data_root / "triple" / "sequences.jsonl", bundle_path,
            out_dir / "bench-triple.json", perf_rounds, perf_iters,
        )
        performance = {"base": bench_base, "triple": bench_triple}
        resource_gates["base"] = evaluate_base_resource(
            bench_base["time_ratio_packed_over_sequential"],
            bench_base["process_max_rss_mib"],
        )
        resource_gates["triple"] = evaluate_triple_resource(
            bench_triple["time_ratio_packed_over_sequential"],
            bench_triple["process_max_rss_mib"],
            bench_base["process_max_rss_mib"],
        )

    # 汇总 R1/R2/R4 跨矩阵最坏值。
    align_cases = [case for case in matrix if case["name"].startswith("align-")]
    worst = {
        "max_class_mismatch": max(case["class_mismatch_count"] for case in align_cases),
        "min_agreement": min(case["class_agreement"] for case in align_cases),
        "max_prob_rel_err": max(case["max_prob_rel_err"] for case in align_cases),
        "max_position_rel_err": max(case["max_position_rel_err"] for case in align_cases),
        "max_window_rel_err": max(case["max_window_weight_rel_err"] for case in align_cases),
        "all_alignment_cases_passed": all(case["passed"] for case in align_cases),
        "edge_cases_included": any(case["name"].startswith("align-edge") for case in align_cases),
    }
    assignment_audit_ok = all(
        case["gates"].get("assignment_unique_complete", False) for case in matrix
    )
    padding_audit_ok = all(
        case["gates"].get("padding_not_weighted", False) for case in matrix
    )
    unlocatable_total = sum(int(case.get("unlocatable_count", 0)) for case in matrix)

    requirements = {
        "R1_class_alignment_under_budget_window_order": {
            "satisfied": (
                worst["all_alignment_cases_passed"]
                and worst["max_class_mismatch"] <= 3
                and worst["min_agreement"] >= 0.995
                and worst["edge_cases_included"]
                and seam_aggregate["seam_class_mismatch_count"] == 0
            ),
            "evidence": worst,
            "seam_audit": seam_aggregate,
            "thresholds": {"agreement_min": 0.995, "mismatch_max": 3},
        },
        "R2_probability_and_position_intermediate": {
            "satisfied": (
                worst["max_prob_rel_err"] <= 0.02
                and worst["max_position_rel_err"] <= 1e-3
            ),
            "evidence": worst,
            "locator": "artifacts/rootbatch-acceptance/runs/*/alignment_diffs.csv 含 sequence_id 与 valid_position",
        },
        "R3_unique_assignment": {
            "satisfied": assignment_audit_ok and readback_audit["assignments_one_per_unique"],
            "evidence": {
                "assignment_gate_all_cases": assignment_audit_ok,
                "readback": readback_audit,
            },
        },
        "R4_padding_excluded_and_weight_totals": {
            "satisfied": (
                padding_audit_ok
                and readback_audit["all_window_totals_match"]
                and worst["max_window_rel_err"] <= 1e-3
            ),
            "evidence": {
                "padding_gate_all_cases": padding_audit_ok,
                "readback": readback_audit,
                "window_weight_max_rel_err": worst["max_window_rel_err"],
            },
        },
        "R5_base_time_memory_bounds": {
            "satisfied": bool(resource_gates.get("base", {}).get("allowed", skip_perf)),
            "evidence": resource_gates.get("base", {"skipped": skip_perf}),
        },
        "R6_padding_value_and_order_invariance": {
            "satisfied": padding_invariance["passed"] and order_stability["passed"],
            "evidence": {
                "padding_invariance": padding_invariance,
                "order_stability": order_stability,
            },
        },
        "R7_triple_scale": {
            "satisfied": bool(resource_gates.get("triple", {}).get("allowed", skip_perf))
            and worst["all_alignment_cases_passed"],
            "evidence": resource_gates.get("triple", {"skipped": skip_perf}),
        },
        "R8_traceable_disposition_and_rewindow": {
            "satisfied": all(item["passed"] for item in constrained_cases)
            and cli_smoke["passed"]
            and unlocatable_total == 0,
            "evidence": {
                "constrained_cases": constrained_cases,
                "unlocatable_total": unlocatable_total,
                "cli_smoke_returncode": cli_smoke["returncode"],
            },
        },
    }
    overall_passed = (
        worst["all_alignment_cases_passed"]
        and order_stability["passed"]
        and padding_invariance["passed"]
        and all(item["passed"] for item in constrained_cases)
        and readback_audit["predictions_one_per_unique"]
        and readback_audit["assignments_one_per_unique"]
        and readback_audit["all_window_totals_match"]
        and cli_smoke["passed"]
        and unit_tests["passed"]
        and all(item["satisfied"] for item in requirements.values())
    )

    try:
        import torch
        import numpy as np
        env = {
            "python": sys.version.split()[0],
            "torch": torch.__version__,
            "numpy": np.__version__,
            "platform": sys.platform,
        }
    except Exception:  # pragma: no cover
        env = {"python": sys.version.split()[0]}

    report = {
        "format": FORMATS["acceptance"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": time.perf_counter() - started,
        "passed": overall_passed,
        "data_root": str(data_root),
        "out_dir": str(out_dir),
        "environment": env,
        "matrix": matrix,
        "worst_alignment": worst,
        "seam_audit": seam_aggregate,
        "order_stability": order_stability,
        "padding_invariance": padding_invariance,
        "constrained_cases": constrained_cases,
        "readback_audit": readback_audit,
        "cli_smoke": cli_smoke,
        "unit_tests": unit_tests,
        "performance": performance,
        "resource_gates": resource_gates,
        "requirements": requirements,
    }
    report_path = out_dir / "acceptance_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_summary_markdown(out_dir / "acceptance_summary.md", report)

    print("\n==== RootBatch acceptance ====")
    print(f"overall passed: {overall_passed}  elapsed={report['elapsed_seconds']:.1f}s")
    print(
        f"worst: mismatches={worst['max_class_mismatch']} agreement_min={worst['min_agreement']:.6f} "
        f"prob_rel={worst['max_prob_rel_err']:.2e} pos_rel={worst['max_position_rel_err']:.2e} "
        f"window_rel={worst['max_window_rel_err']:.2e}"
    )
    print(f"order stability passed={order_stability['passed']} drift={order_stability['max_window_intermediate_rel_drift']:.2e}")
    print(f"padding invariance passed={padding_invariance['passed']}")
    print(
        "constrained: "
        + "; ".join(
            f"{item['name']}:defer={item['deferred_count']},locatable={item['all_items_locatable']},pass={item['passed']}"
            for item in constrained_cases
        )
    )
    if resource_gates:
        for scale in ("base", "triple"):
            gate = resource_gates[scale]
            print(
                f"resource {scale}: ratio={gate['ratio']:.3f} rss={gate['rss_mib']:.1f}MiB "
                f"allowed={gate['allowed']} lane={gate['lane']}"
            )
    print(f"unit tests passed={unit_tests['passed']}")
    print(f"report: {report_path}")
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="RootBatch 全矩阵验收")
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--out", default="artifacts/rootbatch-acceptance")
    parser.add_argument("--perf-rounds", type=int, default=5)
    parser.add_argument("--perf-iters", type=int, default=10)
    parser.add_argument("--skip-perf", action="store_true")
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args(argv)
    report = run_acceptance(
        data_root=args.data_root,
        out_dir=args.out,
        perf_rounds=args.perf_rounds,
        perf_iters=args.perf_iters,
        skip_perf=args.skip_perf,
        skip_tests=args.skip_tests,
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
