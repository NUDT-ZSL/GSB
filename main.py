from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from woodgrade import __version__
from woodgrade.history import HistoryStore
from woodgrade.model import (
    digest_json,
    load_scenario,
    validate_scenario,
    write_json,
)
from woodgrade.plans import simulate_plans
from woodgrade.recovery import build_recovery_order
from woodgrade.simulation import simulate_events
from woodgrade.verification import verify_with_full_recompute


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Offline wood-grading fault propagation and recovery simulator"
    )
    parser.add_argument(
        "--input",
        default="artifacts/sample",
        help="scenario.json file or directory with the five split input files",
    )
    parser.add_argument("--out", default="artifacts/run", help="result output directory")
    parser.add_argument(
        "--history-dir",
        default="artifacts/history",
        help="versioned history directory",
    )
    parser.add_argument(
        "--rate-limit-scale",
        type=float,
        default=1.0,
        help="scale configured per-section rate limits for a what-if run",
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help="skip versioned history persistence",
    )
    return parser.parse_args()


def _write_validation_failure(out_dir: Path, raw: dict[str, Any], validation: dict[str, Any]) -> None:
    payload = {
        "schema": "woodgrade-validation-v1",
        "input_digest": digest_json(raw),
        "validation": validation,
        "decision": "rejected",
    }
    write_json(out_dir / "validation.json", payload)
    summary = [
        "# 推演拒绝",
        "",
        f"- 冲突类型：{validation['conflict_type_count']}",
        f"- 冲突条目：{validation['error_count']}",
        "",
        "## 结构化冲突",
    ]
    for conflict in validation["conflicts"]:
        summary.append(
            f"- `{conflict['type']}`（{conflict['category']}，{conflict['occurrence_count']} 次）："
            f"{', '.join(conflict['ids'])}"
        )
    (out_dir / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")


def _acceptance(
    simulation: dict[str, Any],
    plans: dict[str, Any],
    recovery: dict[str, Any],
    verification: dict[str, Any],
) -> dict[str, Any]:
    checks = {
        "independent_recompute_consistent": verification["consistent"],
        "recovery_order_feasible": recovery["validation"]["feasible"],
        "all_sections_reachable_after_recovery": recovery["validation"][
            "all_sections_reachable_after_recovery"
        ],
        "throttle_impacted_services_non_increasing": plans[
            "throttle_impact_monotonicity"
        ]["ok"],
        "bypass_capacity_respected": plans["bypass_capacity_audit"]["ok"]
        and plans["bypass_monotonicity"]["ok"],
        "threshold_changes_recommendation": plans["threshold_sensitivity"][
            "recommendation_changes_with_threshold"
        ],
    }
    all_ok = all(checks.values())
    return {
        "status": "ok" if all_ok else "attention_required",
        "all_checks_passed": all_ok,
        "checks": checks,
        "independent_checked_events": verification["checked_events"],
        "independent_checked_service_cells": verification["checked_service_cells"],
        "independent_difference_count": verification["difference_count"],
        "event_count": simulation["summary"]["event_count"],
        "blocked_detections": simulation["summary"]["blocked_detection_count"],
    }


def _summary_markdown(result: dict[str, Any], input_path: str, out_dir: Path) -> str:
    simulation = result["simulation"]
    plans = result["plans"]
    recovery = result["recovery"]
    verification = result["verification"]
    acceptance = result["acceptance"]
    history = result.get("history", {})

    lines = [
        "# 木材分级传输分选线故障推演",
        "",
        f"- 输入：`{input_path}`",
        f"- 输入摘要：`{result['input_digest']}`",
        f"- 输出目录：`{out_dir}`",
        f"- 结论：`{acceptance['status']}`",
        f"- 推荐预案：`{plans['recommended_plan']}`",
        f"- 历史版本：`{history.get('version', '-')}`（{history.get('mode', 'disabled')}）",
        "",
        "## 逐事件故障传播",
        "",
        "| 事件 | 时刻 | 类型 | 目标 | 失效服务数 | 区段损失 | 窗口阻断 | 累计阻断 |",
        "|---|---:|---|---|---:|---:|---:|---:|",
    ]
    for event in simulation["events"]:
        lines.append(
            f"| {event['event_id']} | {event['time']:g} | {event['event_type']} | "
            f"`{event['target']}` | {event['failed_service_count']} | "
            f"{event['weighted_availability_loss']:.6f} | "
            f"{event['detection_window']['blocked']} | "
            f"{event['detection_window']['cumulative_blocked']} |"
        )
    lines.extend(
        [
            "",
            "## 降级预案对比",
            "",
            "| 预案 | 权重可用性损失 | 阻断检测 | 送达检测 | 受影响服务数 |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for row in plans["comparison_table"]:
        lines.append(
            f"| `{row['plan']}` | {row['weighted_availability_loss']:.6f} | "
            f"{row['blocked_detections']:g} | {row['delivered_detections']:g} | "
            f"{row['impacted_service_count']} |"
        )
    lines.extend(
        [
            "",
            f"**推荐理由：** {plans['recommendation_reason']}",
            "",
            "## 阈值敏感性",
            "",
            "| 阈值缩放 | 限流损失 | 旁路损失 | 推荐 |",
            "|---:|---:|---:|---|",
        ]
    )
    for row in plans["threshold_sensitivity"]["rows"]:
        lines.append(
            f"| {row['threshold_scale']:g} | {row['throttle_loss']:.6f} | "
            f"{row['bypass_loss']:.6f} | `{row['recommendation']}` |"
        )
    lines.extend(
        [
            "",
            "## 恢复顺序",
            "",
            "| 顺序 | 节点 | 层 | 恢复代价 | 依赖深度 |",
            "|---:|---|---:|---:|---:|",
        ]
    )
    if recovery["ordered_actions"]:
        for action in recovery["ordered_actions"]:
            lines.append(
                f"| {action['order_index']} | `{action['node_id']}` | {action['layer']} | "
                f"{action['recovery_cost']:g} | {action['dependency_depth']} |"
            )
    else:
        lines.append("| - | 未输出顺序 | - | - | - |")
    lines.extend(
        [
            "",
            f"- 恢复顺序可行性：`{recovery['validation']['feasible']}`",
            "- 原事件序列冲突："
            f"{len(recovery['source_event_order']['conflicts'])}",
            "",
            "## 独立校验",
            "",
            f"- 逐事件逐服务核对：`{verification['consistent']}`，差异 "
            f"{verification['difference_count']} 条",
            f"- 核对服务单元：{verification['checked_service_cells']}",
            f"- 核对区段单元：{verification['checked_section_cells']}",
        ]
    )
    for name, passed in acceptance["checks"].items():
        lines.append(f"- `{name}`：`{passed}`")
    lines.extend(
        [
            "",
            "## 留档",
            "",
            f"- 版本文件：`{history.get('version_file', '-')}`",
            f"- 运行记录：`{history.get('run_file', '-')}`",
            f"- 校验文件：`verification.json`",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    args = _parse_args()
    if args.rate_limit_scale < 0:
        raise SystemExit("--rate-limit-scale must be non-negative")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = load_scenario(args.input)
    validation = validate_scenario(raw)
    if not validation["valid"]:
        _write_validation_failure(out_dir, raw, validation)
        print(
            json.dumps(
                {
                    "status": "rejected",
                    "conflict_type_count": validation["conflict_type_count"],
                    "error_count": validation["error_count"],
                    "output": str(out_dir),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 2

    input_snapshot = {
        "graph": raw["graph"],
        "ledger": raw["ledger"],
        "detection_events": raw["detection_events"],
        "control_events": raw["control_events"],
        "config": raw["config"],
        "run_parameters": {
            "rate_limit_scale": args.rate_limit_scale,
            "simulator_version": __version__,
        },
    }
    simulation = simulate_events(raw)
    plans = simulate_plans(raw, simulation, rate_limit_scale=args.rate_limit_scale)
    recovery = build_recovery_order(raw)
    verification = verify_with_full_recompute(raw, simulation)
    acceptance = _acceptance(simulation, plans, recovery, verification)

    result: dict[str, Any] = {
        "schema": "woodgrade-result-v1",
        "generator": {"name": "woodgrade-offline-simulator", "version": __version__},
        "input_path": str(Path(args.input)),
        "input_digest": digest_json(input_snapshot),
        "run_parameters": input_snapshot["run_parameters"],
        "validation": validation,
        "simulation": simulation,
        "plans": plans,
        "recovery": recovery,
        "verification": verification,
        "audits": {
            "throttle_impact_monotonicity": plans["throttle_impact_monotonicity"],
            "bypass_capacity": plans["bypass_capacity_audit"],
            "bypass_monotonicity": plans["bypass_monotonicity"],
        },
        "acceptance": acceptance,
    }
    if args.no_history:
        result["history"] = {
            "version": None,
            "mode": "disabled",
            "content_changed": False,
            "history_versions": 0,
        }
    else:
        store = HistoryStore(args.history_dir)
        result["history"] = store.record_run(input_snapshot, result)

    verification_payload = {
        "schema": verification["schema"],
        "input_digest": result["input_digest"],
        "consistent": verification["consistent"],
        "difference_count": verification["difference_count"],
        "differences": verification["differences"],
        "checked_events": verification["checked_events"],
        "checked_service_cells": verification["checked_service_cells"],
        "checked_section_cells": verification["checked_section_cells"],
        "event_checks": verification["event_checks"],
        "service_checks": verification["service_checks"],
        "section_checks": verification["section_checks"],
    }
    write_json(out_dir / "verification.json", verification_payload)
    write_json(out_dir / "validation.json", result["validation"])
    write_json(out_dir / "result.json", result)
    (out_dir / "summary.md").write_text(
        _summary_markdown(result, args.input, out_dir),
        encoding="utf-8",
    )

    output_files = [
        out_dir / "validation.json",
        out_dir / "verification.json",
        out_dir / "result.json",
        out_dir / "summary.md",
    ]
    manifest = {
        "schema": "woodgrade-output-manifest-v1",
        "input_digest": result["input_digest"],
        "files": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in output_files
        },
    }
    write_json(out_dir / "manifest.json", manifest)

    print(
        json.dumps(
            {
                "status": acceptance["status"],
                "out": str(out_dir),
                "input_digest": result["input_digest"],
                "recommended_plan": plans["recommended_plan"],
                "verification_consistent": verification["consistent"],
                "recovery_feasible": recovery["validation"]["feasible"],
                "history_version": result["history"].get("version"),
                "history_mode": result["history"].get("mode"),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0 if acceptance["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
