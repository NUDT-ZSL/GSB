from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import read_json, write_json


def circular_direction_error(estimated: float, truth: float) -> float:
    difference = abs((estimated - truth + 90.0) % 180.0 - 90.0)
    return float(difference)


def _check(name: str, expected: Any, actual: Any, passed: bool, detail: str = "") -> dict[str, Any]:
    return {
        "name": name,
        "expected": expected,
        "actual": actual,
        "status": "PASS" if passed else "FAIL",
        "detail": detail,
    }


def run_acceptance(config, sample_dir: str | Path, output_dir: str | Path) -> dict[str, Any]:
    sample_path = Path(sample_dir)
    result_path = Path(output_dir) / "analysis_summary.json"
    if not result_path.exists():
        raise FileNotFoundError(f"缺少分析结果 {result_path}，请先运行 analyze/all")
    summary = read_json(result_path)
    truth = read_json(sample_path / "ground_truth.json")
    acceptance_cfg = config.raw.get("acceptance", {})

    checks: list[dict[str, Any]] = []
    texture = summary["texture"]
    texture_truth = truth["texture"]
    period_error = abs(float(texture["period_px"]) - float(texture_truth["period_px"]))
    direction_error = circular_direction_error(float(texture["direction_deg"]), float(texture_truth["direction_deg"]))
    period_limit = float(acceptance_cfg.get("period_error_px_max", 1.1))
    direction_limit = float(acceptance_cfg.get("direction_error_deg_max", 2.5))
    checks.append(
        _check(
            "纹理主周期偏差",
            f"<= {period_limit} px",
            round(period_error, 4),
            period_error <= period_limit and texture.get("status") == "OK",
            f"估计 {texture.get('period_px')} px，真值 {texture_truth['period_px']} px",
        )
    )
    checks.append(
        _check(
            "纹理主方向偏差",
            f"<= {direction_limit}°",
            round(direction_error, 4),
            direction_error <= direction_limit and texture.get("status") == "OK",
            f"估计 {texture.get('direction_deg')}°，真值 {texture_truth['direction_deg']}°",
        )
    )

    offset_rows = summary.get("offset_rows", [])
    offset_limit = float(acceptance_cfg.get("offset_error_px_max", 1.25))
    offset_errors = [float(row["abs_error_px"]) for row in offset_rows if row.get("abs_error_px") is not None]
    max_offset_error = max(offset_errors) if offset_errors else None
    anomalous = [row["stroke_id"] for row in offset_rows if row.get("status") == "ANOMALOUS"]
    checks.append(
        _check(
            "逐笔画法向偏移一致性",
            f"每笔画误差 <= {offset_limit} px 且无异常笔画",
            {"max_abs_error_px": round(max_offset_error, 4) if max_offset_error is not None else None, "anomalous_strokes": anomalous},
            max_offset_error is not None and max_offset_error <= offset_limit and not anomalous,
            "偏移由边界样本法向梯度投影计算，并与注入高斯洇散真值比较",
        )
    )

    order = summary["order"]
    expected_reversed = [int(x) for x in acceptance_cfg.get("require_reversed_stroke_ids", [])]
    actual_reversed = [int(x) for x in order.get("reversed_stroke_ids", [])]
    hit = sorted(actual_reversed) == sorted(expected_reversed)
    expected_pairs = [pair for pair in truth.get("order_truth", {}).get("injected_reversed_pairs", [])]
    checklist = {tuple(row["pair"]): row for row in order.get("checklist", []) if "pair" in row}
    pair_results = []
    pairs_ok = True
    for pair in expected_pairs:
        key = (int(pair[0]), int(pair[1]))
        row = checklist.get(key) or checklist.get(tuple(reversed(key)))
        status = row.get("status") if row else "MISSING"
        pair_results.append({"pair": list(key), "status": status})
        pairs_ok &= status == "REVERSED"
    checks.append(
        _check(
            "逆序笔画命中",
            {"expected_reversed_stroke_ids": expected_reversed, "expected_pairs": expected_pairs},
            {"actual_reversed_stroke_ids": actual_reversed, "pair_results": pair_results},
            hit and pairs_ok,
            "合成样本在第 2/3 笔交叉带注入了与标注顺序相反的叠合",
        )
    )

    monotone_ok = summary.get("monotone", {}).get("status") == "OK"
    checks.append(
        _check(
            "洇散边界混合比例单调性",
            "OK，无 E_MONOTONE 首个违反",
            summary.get("monotone", {}).get("status"),
            monotone_ok,
            str(summary.get("monotone", {}).get("message", "")),
        )
    )

    incremental = summary.get("incremental", {})
    inc_comparison = incremental.get("comparison", {})
    inc_arrays = inc_comparison.get("arrays", {})
    max_quantized_diff = 0
    first_exceed = None
    for name, details in inc_arrays.items():
        max_quantized_diff = max(max_quantized_diff, int(details.get("max_abs_diff", 0) or 0))
        if details.get("first_exceed") and first_exceed is None:
            first_exceed = {"array": name, **details["first_exceed"]}
    tolerance_levels = int(acceptance_cfg.get("incremental_max_quantized_diff", 1))
    incremental_ok = bool(incremental.get("consistent")) and max_quantized_diff <= tolerance_levels and first_exceed is None
    checks.append(
        _check(
            "单笔画修正局部重算一致性",
            f"最大量化差 <= {tolerance_levels} 级且无首个超容差位置",
            {"max_quantized_diff": max_quantized_diff, "first_exceed": first_exceed},
            incremental_ok,
            f"修正笔画 {incremental.get('correction', {}).get('stroke_id')} 的影响域与全量修正结果逐像素比对",
        )
    )

    replay = summary.get("replay", {})
    replay_ok = bool(replay.get("ledger_matches")) and replay.get("first_hash") == replay.get("second_hash")
    checks.append(
        _check(
            "同一输入账本重放一致性",
            "两次 canonical ledger SHA256 完全相同",
            {"first": replay.get("first_hash"), "second": replay.get("second_hash"), "matches": replay.get("ledger_matches")},
            replay_ok and bool(acceptance_cfg.get("replay_ledger_must_match", True)),
            "账本内容不含运行时间或非确定字段",
        )
    )

    required_files = [
        "report.html",
        "ledger/ledger.json",
        "tables/boundary_offsets.csv",
        "tables/order_checklist.csv",
        "incremental/incremental_consistency.json",
    ]
    missing_files = [name for name in required_files if not (Path(output_dir) / name).exists()]
    checks.append(
        _check(
            "可复核产物完整性",
            required_files,
            {"missing": missing_files},
            not missing_files,
            "HTML 报告、账本、表格和增量依据均已落盘",
        )
    )

    passed = all(check["status"] == "PASS" for check in checks)
    report = {
        "sample_id": truth.get("sample_id"),
        "status": "PASS" if passed else "FAIL",
        "checks": checks,
        "texture_period_error_px": round(period_error, 6),
        "texture_direction_error_deg": round(direction_error, 6),
        "max_offset_error_px": round(max_offset_error, 6) if max_offset_error is not None else None,
        "reversed_stroke_ids": actual_reversed,
        "incremental_max_quantized_diff": max_quantized_diff,
        "replay_ledger_matches": replay_ok,
    }
    write_json(Path(output_dir) / "acceptance_report.json", report)
    return report
