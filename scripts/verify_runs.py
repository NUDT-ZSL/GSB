#!/usr/bin/env python3
"""Compare repeated deterministic runs and generate the final acceptance report."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from verify_run import verify_run  # noqa: E402


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def hash_json(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def conclusion(analysis: dict[str, Any]) -> dict[str, Any]:
    return {
        "scenario_id": analysis.get("scenario_id"),
        "clients": analysis.get("clients"),
        "scope_coverage": analysis.get("scope_coverage"),
        "counts": {
            key: analysis["counts"][key]
            for key in [
                "expected_connections",
                "expected_requests",
                "client_requests",
                "server_requests",
                "server_attribution_violation_events",
                "attribution_error_requests",
                "attribution_error_connections",
                "forced_disconnect_connections",
                "affected_connections",
                "old_material_requests_after_coexistence",
            ]
        },
        "certificate_material": {
            key: analysis["certificate_material"][key]
            for key in [
                "old_connections_verified",
                "old_connections_total",
                "new_connections_verified",
                "new_connections_total",
                "old_fingerprint_sha256",
                "new_fingerprint_sha256",
            ]
        },
        "deterministic_workload": {
            "switch_measurement_window_s": analysis["sla"]["switch_measurement_window_s"],
            "existing_long_switch_requests": analysis["sla"]["existing_long_switch_requests"],
            "existing_long_switch_success": analysis["sla"]["existing_long_switch_success"],
            "existing_long_connections": analysis["sla"]["existing_long_connections"],
            "success_threshold_pct": analysis["sla"]["success_threshold_pct"],
            "throughput_drop_limit_pct": analysis["sla"]["throughput_drop_limit_pct"],
            "p99_increase_limit_ms": analysis["sla"]["p99_increase_limit_ms"],
            "frame_rps_limit": analysis["sla"]["frame_rps_limit"],
            "switch_duration_limit_s": analysis["sla"]["switch_duration_limit_s"],
        },
        "compliance": {
            "existing_long_success": analysis["sla"][
                "existing_long_switch_success_rate_pct"
            ]
            >= analysis["sla"]["success_threshold_pct"],
            "forced_reconnect_rate": analysis["sla"]["forced_reconnect_rate_pct"] <= 0.5,
            "throughput_drop": analysis["sla"]["throughput_drop_pct"] <= 15.0,
            "p99_increase": analysis["sla"]["p99_increase_ms"] <= 50.0,
            "frame_load": analysis["sla"]["baseline_frame_rps"] >= 400.0
            if analysis["clients"] >= 400
            else True,
            "switch_duration": analysis["sla"]["rotation_to_all_new_connections_s"] <= 30.0,
            "no_attribution_error": analysis["counts"]["attribution_error_requests"] == 0
            and analysis["counts"]["attribution_error_connections"] == 0,
            "no_old_request_after_coexistence": analysis["counts"][
                "old_material_requests_after_coexistence"
            ]
            == 0,
        },
    }


def discover(results_root: Path, group: str) -> list[Path]:
    return sorted(
        [
            path
            for path in results_root.glob(f"{group}-r*")
            if path.is_dir() and (path / "analysis.json").exists()
        ],
        key=lambda path: path.name,
    )


def render_report(results_root: Path, groups: dict[str, list[dict[str, Any]]], consistency: dict[str, Any]) -> str:
    lines = [
        "# 冰雕工坊证书轮换验收报告",
        "",
        "报告由固定种子客户端、C/OpenSSL 服务端日志和逐条真值校验器自动生成。",
        "",
    ]
    all_passed = all(run["analysis"]["passed"] for runs in groups.values() for run in runs)
    all_consistent = all(item["consistent"] for item in consistency["groups"].values())
    lines.append(f"**总体结论：{'通过' if all_passed and all_consistent else '未通过'}**")
    lines.extend(
        [
            "",
            "## 运行指标",
            "",
            "| 组别 | 运行 | 展位 | 预期请求 | 长连接成功率 | 重连率 | 归属错误 | 基线RPS | 切换RPS | 吞吐下降 | 基线P99 | 切换P99 | P99增量 | 结果 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for group, runs in groups.items():
        for run in runs:
            analysis = run["analysis"]
            sla = analysis["sla"]
            counts = analysis["counts"]
            lines.append(
                f"| {group} | {run['run_dir'].name} | {analysis['clients']} | "
                f"{counts['expected_requests']} | "
                f"{sla['existing_long_switch_success_rate_pct']:.4f}% | "
                f"{sla['forced_reconnect_rate_pct']:.4f}% | "
                f"{counts['attribution_error_requests']}/{counts['attribution_error_connections']} | "
                f"{sla['throughput_baseline_core_rps']:.2f} | "
                f"{sla['throughput_switch_core_rps']:.2f} | "
                f"{sla['throughput_drop_pct']:.3f}% | "
                f"{sla['baseline_p99_latency_ms']:.3f} | "
                f"{sla['switch_p99_latency_ms']:.3f} | "
                f"{sla['p99_increase_ms']:.3f} | "
                f"{'PASS' if analysis['passed'] else 'FAIL'} |"
            )
    lines.extend(
        [
            "",
            "## 固定种子重复性",
            "",
            "| 组别 | 次数 | 连接清单 | 请求对照 | 展位清单 | 范围结论 |",
            "|---|---:|---|---|---|---|",
        ]
    )
    for group, item in consistency["groups"].items():
        lines.append(
            f"| {group} | {item['repetition_count']} | "
            f"{'一致' if item['connections_unique'] == 1 else '不一致'} | "
            f"{'一致' if item['requests_unique'] == 1 else '不一致'} | "
            f"{'一致' if item['booth_checklist_unique'] == 1 else '不一致'} | "
            f"{'一致' if item['conclusions_unique'] == 1 else '不一致'} |"
        )
    lines.extend(["", "## 连接作用范围", ""])
    for group, runs in groups.items():
        analysis = runs[0]["analysis"]
        scope = analysis["scope_coverage"]
        cert = analysis["certificate_material"]
        sla = analysis["sla"]
        lines.append(
            f"- `{group}`：既有长连接 {scope['existing_long']}、空闲复用 {scope['idle_reuse']}、"
            f"切换中新建 {scope['new_during_switch']}、切换后新建 {scope['new_after_switch']}。"
        )
        lines.append(
            f"- `{group}`：旧材料 {cert['old_connections_verified']}/{cert['old_connections_total']}，"
            f"新材料 {cert['new_connections_verified']}/{cert['new_connections_total']}。"
        )
        lines.append(
            f"- `{group}`：测量窗口 {sla['switch_measurement_window_s']:.1f}s，"
            f"轮换至最后新连接 {sla['rotation_to_all_new_connections_s']:.2f}s（限制 30s）。"
        )
    guard_path = results_root / "guard-test" / "guard-test-result.json"
    if guard_path.exists():
        guard_result = load_json(guard_path)
        lines.extend(
            [
                "",
                "## 归属守卫负向测试",
                "",
                f"- 结果：**{'通过' if guard_result.get('passed') else '未通过'}**；"
                f"断言数：{len(guard_result.get('assertions', []))}。",
                "- 测试在展位 1 的已注册 TLS 连接上发送声称属于展位 2 的请求；"
                "服务端记录 `attribution_violation`、返回 409 并关闭该违规连接。",
                "- 同一轮中展位 2 的合法连接仍获得逐字段匹配的灯光回执，证明隔离边界未受影响。",
                "- 详细记录：`results/guard-test/requests.jsonl` 与 `results/guard-test/guard-test-result.json`。",
            ]
        )
    lines.extend(
        [
            "",
            "## 核对产物",
            "",
            "- `expected_connections.jsonl`、`expected_requests.jsonl`：固定种子真值。",
            "- `connections.jsonl`：accept/open/close、证书代次、指纹和断开原因。",
            "- `requests.jsonl`：每条请求的实际连接、展位、参数、灯光回执和校验值。",
            "- `booth_checklist.csv`：每个展位的分类连接核对清单。",
            "- `booth_connection_checklist.csv`：每条连接的影响状态与证据。",
            "- `canonical_hashes.json`、`repeat-consistency.json`：跨运行逐字段一致性证据。",
            "",
        ]
    )
    if not all_passed or not all_consistent:
        lines.extend(["## 失败项", ""])
        for group, runs in groups.items():
            for run in runs:
                for failure in run["analysis"].get("failures", []):
                    lines.append(f"- `{run['run_dir'].name}`: {failure}")
        lines.append("")
    report = "\n".join(lines)
    (results_root / "ACCEPTANCE_REPORT.md").write_text(report, encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-root", type=Path, default=ROOT_DIR / "results")
    parser.add_argument("--expect", action="append", default=[])
    args = parser.parse_args()
    results_root = args.results_root.resolve()
    expectations = {"c400": 5, "c900": 1}
    for item in args.expect:
        group, count_text = item.split("=", 1)
        expectations[group] = int(count_text)

    groups: dict[str, list[dict[str, Any]]] = {}
    consistency_groups: dict[str, Any] = {}
    overall_ok = True

    for group, expected_count in expectations.items():
        run_dirs = discover(results_root, group)[:expected_count]
        if len(run_dirs) < expected_count:
            print(f"EXPECTATION FAILURE: {group} expected {expected_count}, found {len(run_dirs)}", file=sys.stderr)
            overall_ok = False
        group_runs: list[dict[str, Any]] = []
        hashes = {"connection": [], "request": [], "booth": [], "conclusion": []}
        for run_dir in run_dirs:
            analysis = verify_run(run_dir)
            canonical_hashes = load_json(run_dir / "canonical_hashes.json")
            hashes["connection"].append(canonical_hashes["canonical_connections_sha256"])
            hashes["request"].append(canonical_hashes["canonical_requests_sha256"])
            hashes["booth"].append(canonical_hashes["booth_checklist_sha256"])
            hashes["conclusion"].append(hash_json(conclusion(analysis)))
            group_runs.append({"run_dir": run_dir, "analysis": analysis})
            if not analysis["passed"]:
                overall_ok = False
        summary = {
            "repetition_count": len(group_runs),
            "expected_count": expected_count,
            "connection_hashes": hashes["connection"],
            "request_hashes": hashes["request"],
            "booth_checklist_hashes": hashes["booth"],
            "conclusion_hashes": hashes["conclusion"],
            "connections_unique": len(set(hashes["connection"])),
            "requests_unique": len(set(hashes["request"])),
            "booth_checklist_unique": len(set(hashes["booth"])),
            "conclusions_unique": len(set(hashes["conclusion"])),
        }
        consistent = (
            len(group_runs) == expected_count
            and summary["connections_unique"] == 1
            and summary["requests_unique"] == 1
            and summary["booth_checklist_unique"] == 1
            and summary["conclusions_unique"] == 1
        )
        summary["consistent"] = consistent
        consistency_groups[group] = summary
        groups[group] = group_runs
        if not consistent:
            overall_ok = False

    consistency = {"schema": "ice-workshop-repeat-consistency-v1", "groups": consistency_groups}
    (results_root / "repeat-consistency.json").write_text(
        json.dumps(consistency, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(render_report(results_root, groups, consistency))
    print(f"\nWrote {results_root / 'repeat-consistency.json'}")
    print(f"Wrote {results_root / 'ACCEPTANCE_REPORT.md'}")
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
