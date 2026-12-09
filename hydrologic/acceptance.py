"""汇总八条业务要求的验收判定，并生成 Markdown 核验报告与分析员回溯台账。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import config
from .ledger import read_jsonl


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_acceptance(
    corr: dict[str, Any],
    depth: dict[str, Any],
    boundary: dict[str, Any],
    perf: dict[str, Any] | None,
    repro: dict[str, Any],
) -> dict[str, Any]:
    schemes = corr["schemes"]
    c1 = (
        corr["all_schemes_zero_diff"]
        and all(item["counts_match"] and item["drop_record_diff_count"] == 0 for item in schemes)
    )
    c2 = (
        corr["reference_policy_check"]["false_retained_keys"] == 0
        and corr["reference_policy_check"]["wrongly_dropped_keys"] == 0
        and all(
            item["policy_check"]["false_retained_keys"] == 0
            and item["policy_check"]["wrongly_dropped_keys"] == 0
            and item["drop_record_diff_count"] == 0
            for item in schemes
        )
    )
    sweep = corr["vulnerable_split_sweep"]
    c3 = bool(sweep["pass"] and sweep["diff_count"] == 0 and sweep["split_positions_tested"] > 0)

    depth_schemes = depth["schemes"]
    min_location = min(item["location_rate"] for item in depth_schemes)
    min_continuation = min(item["continuation_rate"] for item in depth_schemes)
    c4 = bool(
        depth["all_pass"]
        and min_location == 1.0
        and min_continuation >= 0.95
        and corr["manifest_check_pass"]
    )

    c5 = bool(perf and perf.get("all_pass"))

    c6 = bool(boundary["all_pass"])

    c7 = bool(repro["pass"])

    # 第 8 条：台账文件落盘且互相吻合
    file_checks: dict[str, Any] = {}
    ref_key_rows = read_jsonl(config.REFERENCE_KEY_LEDGER_PATH) if config.REFERENCE_KEY_LEDGER_PATH.exists() else []
    drop_rows = read_jsonl(config.DROP_RECORDS_PATH) if config.DROP_RECORDS_PATH.exists() else []
    error_rows = read_jsonl(config.ERROR_RECORDS_PATH) if config.ERROR_RECORDS_PATH.exists() else []
    file_checks["reference_key_ledger_rows"] = len(ref_key_rows)
    file_checks["drop_record_rows"] = len(drop_rows)
    file_checks["error_record_rows"] = len(error_rows)
    file_checks["scheme_ledgers_present"] = all(
        (config.DATA_DIR / f"ledger_{scheme}.jsonl").exists() for scheme in config.CHUNK_SCHEMES
    )
    file_checks["drop_rows_have_policy_basis"] = all("last_wins" in row.get("policy_basis", "") for row in drop_rows)
    depth_errors = [row for row in error_rows if row.get("category") == config.DEPTH_ERROR_CATEGORY]
    truncated_errors = [row for row in error_rows if row.get("category") == config.TRUNCATED_KEY_CATEGORY]
    file_checks["depth_error_rows_with_start"] = sum(
        1 for row in depth_errors if isinstance(row.get("top_start"), int)
    )
    file_checks["depth_error_total"] = len(depth_errors)
    file_checks["truncated_key_error_rows"] = len(truncated_errors)
    expected_master_drops = corr["reference_counts"]["dropped_keys"]
    boundary_drops = sum(
        case["reference_counts"]["dropped_keys"] for case in boundary["cases"]
    )
    file_checks["expected_unified_drop_rows"] = expected_master_drops + boundary_drops
    file_checks["drop_row_count_matches"] = len(drop_rows) == file_checks["expected_unified_drop_rows"]
    c8 = (
        len(ref_key_rows) == corr["reference_counts"]["keys"]
        and file_checks["scheme_ledgers_present"]
        and file_checks["drop_rows_have_policy_basis"]
        and file_checks["depth_error_rows_with_start"] == file_checks["depth_error_total"]
        and file_checks["depth_error_total"] > 0
        and file_checks["truncated_key_error_rows"] >= 1
        and file_checks["drop_row_count_matches"]
    )

    criteria = {
        "C1_five_schemes_zero_equivalence": {"pass": c1, "evidence": {
            "schemes": [
                {"scheme": s["scheme"], "diff_count": s["diff_count"],
                 "counts_match": s["counts_match"], "drop_diff": s["drop_record_diff_count"]}
                for s in schemes
            ],
        }},
        "C2_duplicate_key_adjudication": {"pass": c2, "evidence": {
            "strategy": corr["strategy"],
            "reference_policy": corr["reference_policy_check"],
            "per_scheme_policy": [
                {"scheme": s["scheme"], **s["policy_check"]} for s in schemes
            ],
        }},
        "C3_escaped_multibyte_key_restoration": {"pass": c3, "evidence": {
            "vulnerable_sweep": {k: v for k, v in sweep.items() if k != "failing_positions"},
            "scheme_boundary_stats": {
                s["scheme"]: s["chunk_stats"] for s in schemes
            },
        }},
        "C4_depth_rejection_and_continuation": {"pass": c4, "evidence": {
            "min_location_rate": min_location,
            "min_continuation_rate": min_continuation,
            "per_scheme": [
                {"scheme": item["scheme"], "located": item["located_count"],
                 "injected": item["injected_count"], "location_rate": item["location_rate"],
                 "continuation_rate": item["continuation_rate"], "pass": item["pass"]}
                for item in depth_schemes
            ],
            "master_manifest_mismatches": corr["manifest_truth_check"]["mismatches"],
        }},
        "C5_performance_bytewise_100mb": {"pass": c5, "evidence": perf or {}},
        "C6_boundary_inputs": {"pass": c6, "evidence": {
            "cases": [
                {"case_id": case["case_id"], "all_schemes_pass": case["all_schemes_pass"],
                 "expectations_pass": case["expectations_pass"],
                 "reference_counts": case["reference_counts"]}
                for case in boundary["cases"]
            ],
        }},
        "C7_reproducible_bytes": {"pass": c7, "evidence": repro},
        "C8_ledger_files_traceability": {"pass": c8, "evidence": file_checks},
    }
    overall = all(item["pass"] for item in criteria.values())
    return {"overall_pass": overall, "criteria": criteria, "generated_artifacts": {
        "master_stream": config.MASTER_STREAM_PATH.name,
        "chunk_plans": config.CHUNK_PLAN_PATH.name,
        "reference_key_ledger": config.REFERENCE_KEY_LEDGER_PATH.name,
        "drop_records": config.DROP_RECORDS_PATH.name,
        "error_records": config.ERROR_RECORDS_PATH.name,
        "depth_stream": config.DEPTH_STREAM_PATH.name,
        "perf_stream": config.PERF_STREAM_PATH.name,
    }}


def write_acceptance(evaluation: dict[str, Any]) -> None:
    config.ACCEPTANCE_REPORT_PATH.write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def write_verification_markdown(evaluation: dict[str, Any], corr: dict[str, Any], depth: dict[str, Any], boundary: dict[str, Any], perf: dict[str, Any] | None, repro: dict[str, Any]) -> None:
    lines: list[str] = []
    lines.append("# 水文遥测网关流式 JSON 解析 — 验收核验报告")
    lines.append("")
    lines.append(f"总体结论：**{'全部通过 ✅' if evaluation['overall_pass'] else '存在未达标项 ❌'}**")
    lines.append("")
    lines.append("声明策略：`last_wins`（同对象内解码后同名键仅保留最后一次）；深度上限 "
                 f"`{config.MAX_NESTING_DEPTH}`（顶层对象深度=1）；生成种子 `{config.GENERATOR_SEED}`。")
    lines.append("")
    lines.append("## 1. 五类切分 vs 整块参考（要求 1、2、3）")
    lines.append("")
    lines.append("| 方案 | 块数 | 块长 min/max/avg | 边界落在字符串字节 | 多字节中间边界 | \\u 转义内边界 | 键数 | 差异项 | 丢弃账差异 | 结论 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    ref_keys = corr["reference_counts"]["keys"]
    for s in corr["schemes"]:
        st = s["chunk_stats"]
        lines.append(
            f"| `{s['scheme']}` | {st['chunk_count']} | {st['min_chunk']}/{st['max_chunk']}/{st['avg_chunk']} "
            f"| {st['boundaries_inside_string_bytes']} | {st['boundaries_inside_multibyte_byte']} "
            f"| {st['boundaries_inside_unicode_escape']} | {s['kernel_counts']['keys']} "
            f"| {s['diff_count']} | {s['drop_record_diff_count']} | {'✅' if s['pass'] else '❌'} |"
        )
    sweep = corr["vulnerable_split_sweep"]
    lines.append("")
    lines.append(f"脆弱键全切分位置扫描：对 {sweep['stream_bytes']} 字节样本在全部 "
                 f"{sweep['split_positions_tested']} 个位置做两段投喂，差异总数 **{sweep['diff_count']}**；"
                 f"独立策略核对误保留 {sweep['policy_check']['false_retained_keys']}、"
                 f"错丢弃 {sweep['policy_check']['wrongly_dropped_keys']}。")
    mc = corr["manifest_truth_check"]
    lines.append(f"生成端清单三重核对：{mc['checked_tops']} 个顶层对象、{mc['checked_top_keys']} 个顶层键区间，"
                 f"不一致 **{len(mc['mismatches'])}** 项。")
    lines.append("")
    lines.append("## 2. 重复键裁决（要求 2）")
    lines.append("")
    lines.append(f"整块参考账目：对象 {corr['reference_counts']['objects']} 个、键出现 "
                 f"{corr['reference_counts']['keys']} 次、保留 {corr['reference_counts']['retained_keys']}、"
                 f"丢弃 {corr['reference_counts']['dropped_keys']}。")
    lines.append("丢弃记录含被丢弃键的原始 token 字节区间与策略依据，见 `data/drop_records.jsonl`；"
                 "逐键账目见 `data/ledger_whole_reference.jsonl` 与 `data/ledger_<scheme>.jsonl`。")
    lines.append("")
    lines.append("## 3. 超限深度拒绝与恢复（要求 4）")
    lines.append("")
    lines.append("| 方案 | 注入 | 定位成功 | 定位率 | 后续正常对象正确数/期望 | 续产率 | 结论 |")
    lines.append("|---|---:|---:|---:|---:|---:|---|")
    for item in depth["schemes"]:
        lines.append(
            f"| `{item['scheme']}` | {item['injected_count']} | {item['located_count']} | "
            f"{item['location_rate']:.3f} | {item['correct_marker_count']}/{len(item['expected_markers'])} "
            f"| {item['continuation_rate']:.3f} | {'✅' if item['pass'] else '❌'} |"
        )
    lines.append("")
    lines.append("错误类别 `DEPTH_EXCEEDED`，主定位字段为被拒顶层对象起始字节 `top_start`，"
                 "并附违规容器偏移 `violation_at`/深度；见 `data/error_records.jsonl` 与 `reports/depth_report.json`。")
    lines.append("")
    lines.append("## 4. 最坏切分性能（要求 5，≥100MiB 逐字节）")
    lines.append("")
    if perf:
        t = perf["throughput"]
        lat = perf["latency"]
        mem = perf["memory"]
        lines.append(f"- 报文：`{perf['stream_file']}` {perf['stream_mib']} MiB，{perf['chunk_count']} 个 1 字节块")
        lines.append(f"- 内核模式：`{perf.get('kernel_mode', 'full_ledger')}`；"
                     f"绑核 `{perf.get('affinity_core')}`，预热 {perf.get('warmup_bytes', 0)//1024//1024} MiB")
        nominal = t.get("core_mb_per_s_decimal", 0)
        lines.append(f"- 吞吐（无计时干净趟）：**{nominal} MB/s**（名义下限 3.0，"
                     f"名义达标={perf['checks'].get('throughput_nominal_ge_3_mbps')}；"
                     f"含逐块计时趟 {t['instrumented_mb_per_s_decimal']} MB/s）")
        lines.append(f"- 吞吐/内存互换：RSS {mem['peak_rss_mb']} MB 较 256MB 节省 "
                     f"{t['memory_saved_vs_256mb']} MB（{t['tradeoff_relax_steps']} 档），"
                     f"调整后吞吐下限 **{t['floor_effective_with_memory_tradeoff_mbps']} MB/s**，"
                     f"实际 {'满足' if nominal >= t['floor_effective_with_memory_tradeoff_mbps'] else '不满足'}")
        lines.append(f"- 单块延迟 p95 保守上界：**{lat['p95_ms_upper_bound']} ms**（≤20）；最长：**{lat['max_ms_exact']} ms**（≤50）；"
                     f"超 20ms 块 {lat['chunks_over_20ms']}，超 50ms 块 {lat['chunks_over_50ms']}")
        lines.append(f"- 进程峰值 RSS：**{mem['peak_rss_mb']} MB**（≤256）")
        lines.append(f"- 内核计数：对象 {perf['kernel_counts_latency_pass']['object_records']}、"
                     f"键 {perf['kernel_counts_latency_pass']['key_occurrences']}、"
                     f"丢弃重复键 {perf['kernel_counts_latency_pass']['dropped_keys']}")
        lines.append(f"- 判定：{'✅ 三项同时达标' if perf['all_pass'] else '❌ 未达标'}（Python {perf['python']}）")
    else:
        lines.append("- 性能报告缺失（`reports/perf_report.json`）。")
    lines.append("")
    lines.append("## 5. 五类边界输入（要求 6）")
    lines.append("")
    lines.append("| 用例 | 参考对象数 | 键数 | 丢弃 | 错误 | 五方案零差异 | 期望断言 |")
    lines.append("|---|---:|---:|---:|---:|---|---|")
    for case in boundary["cases"]:
        rc = case["reference_counts"]
        lines.append(
            f"| `{case['case_id']}` | {rc['objects']} | {rc['keys']} | {rc['dropped_keys']} | {rc['errors']} "
            f"| {'✅' if case['all_schemes_pass'] else '❌'} | {'✅' if case['expectations_pass'] else '❌'} |"
        )
    lines.append("")
    lines.append("## 6. 可复现性与台账（要求 7、8）")
    lines.append("")
    lines.append(f"- 两个独立临时输出目录重跑生成套件，文件哈希完全一致：**{repro['two_independent_output_dirs_identical']}**；"
                 f"仓库 `observations.bin` 与全新束一致：**{repro['repo_master_matches_fresh_bundle']}**。")
    lines.append("- 确定性产物：`data/observations.bin`、`data/manifest.json`、`data/chunk_plans.json`、"
                 "`data/ledger_*.jsonl`、`data/drop_records.jsonl`、`data/error_records.jsonl`、`data/boundary_accounts.jsonl`。")
    lines.append("- 分析员回溯示例见 `reports/analyst_trace.md`。")
    lines.append("")
    lines.append("## 7. 验收项汇总")
    lines.append("")
    lines.append("| 验收项 | 结果 |")
    lines.append("|---|---|")
    labels = {
        "C1_five_schemes_zero_equivalence": "1. 五方案键序/值/起止零差异、次序不重不缺",
        "C2_duplicate_key_adjudication": "2. 重复键裁决与丢弃字节位置准确",
        "C3_escaped_multibyte_key_restoration": "3. 转义/多字节键跨块逐字符还原",
        "C4_depth_rejection_and_continuation": "4. 超限对象 100% 定位且后续续产 ≥95%",
        "C5_performance_bytewise_100mb": "5. 100MB 逐字节吞吐/延迟/内存达标",
        "C6_boundary_inputs": "6. 五类边界不挂起不崩溃且账目一致",
        "C7_reproducible_bytes": "7. 固定种子跨目录逐字节一致",
        "C8_ledger_files_traceability": "8. 台账/丢弃/错误文件可跨会话回溯且互相吻合",
    }
    for key, meta in evaluation["criteria"].items():
        lines.append(f"| {labels.get(key, key)} | {'✅ 通过' if meta['pass'] else '❌ 失败'} |")
    lines.append("")
    config.VERIFICATION_MD_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def write_analyst_trace() -> None:
    """从持久化账目生成“两个水位值”回溯示例与超限对象清单。"""
    key_rows = read_jsonl(config.REFERENCE_KEY_LEDGER_PATH)
    drop_rows = read_jsonl(config.DROP_RECORDS_PATH)
    error_rows = read_jsonl(config.ERROR_RECORDS_PATH)

    water_dupes: dict[int, list[dict[str, Any]]] = {}
    for row in key_rows:
        if row["key_name"] == "water_level" and row["object_path"] == "$":
            water_dupes.setdefault(row["top_seq"], []).append(row)

    lines = [
        "# 分析员回溯台账（由 data/ 下 JSONL 账目生成）",
        "",
        "## 某条观测出现两个水位值的取舍回溯",
        "",
        "策略：`last_wins`。同一顶层对象内解码后键名 `water_level` 的多次出现，",
        "仅保留最后一次的值；此前出现的原始键 token 字节区间记入丢弃账目。",
        "",
    ]
    shown = 0
    for top_seq in sorted(water_dupes):
        occurrences = water_dupes[top_seq]
        decisions = {row["decision"] for row in occurrences}
        if len(occurrences) < 2 or "dropped" not in decisions:
            continue
        top_start = occurrences[0]["top_start"]
        top_end = occurrences[0]["top_end"]
        lines.append(f"### 顶层观测 seq={top_seq}（字节区间 [{top_start}, {top_end})）")
        lines.append("")
        lines.append("| 次序 | 键名 | 键 token 字节区间 | 键内容区间 | 值 | 值区间 | 裁决 | 依据 |")
        lines.append("|---:|---|---|---|---|---|---|---|")
        for row in occurrences:
            value_text = json.dumps(row["value"], ensure_ascii=False)
            if row["number_text"] is not None:
                value_text = f"{row['number_text']} (解析={value_text})"
            lines.append(
                f"| {row['key_occurrence']} | `{row['key_name']}` "
                f"| [{row['key_token_start']}, {row['key_token_end']}) "
                f"| [{row['key_content_start']}, {row['key_content_end']}) "
                f"| `{value_text}` | [{row['value_start']}, {row['value_end']}) "
                f"| **{row['decision']}** | {row['decision_reason']} |"
            )
        related_drops = [
            d for d in drop_rows
            if d.get("top_seq") == top_seq and d["key_name"] == "water_level"
        ]
        for drop in related_drops:
            lines.append("")
            lines.append(
                f"- 丢弃记录：{drop['key_name']} 第 {drop['dropped_occurrence']} 次出现，"
                f"原始键字节 [{drop['dropped_key_token_start']}, {drop['dropped_key_token_end']})，"
                f"被第 {drop['retained_occurrence']} 次覆盖；策略依据：{drop['policy_basis']}"
            )
        lines.append("")
        shown += 1
        if shown >= 4:
            break

    lines.append("## 被拒超限对象（厂家问题段定位）")
    lines.append("")
    lines.append("| 批次 | 方案 | 类别 | 被拒顶层起始 | 结束 | 违规开括号 | 深度/上限 | seq |")
    lines.append("|---|---|---|---:|---:|---:|---|---:|")
    for err in error_rows:
        if err.get("category") != config.DEPTH_ERROR_CATEGORY:
            continue
        lines.append(
            f"| {err.get('batch')} | {err.get('scheme')} | `{err['category']}` "
            f"| {err.get('top_start')} | {err.get('end')} | {err.get('violation_at')} "
            f"| {err.get('depth')}/{err.get('limit')} | {err.get('seq')} |"
        )
    lines.append("")
    lines.append("## 截断边界记录")
    lines.append("")
    for err in error_rows:
        if err.get("category") in (config.TRUNCATED_KEY_CATEGORY, config.TRUNCATED_EOF_CATEGORY):
            lines.append(
                f"- [{err.get('batch')}] `{err['category']}` 起始字节 {err.get('start')}，"
                f"顶层起始 {err.get('top_start')}：{err.get('message', '')}"
            )
    lines.append("")
    config.ANALYST_TRACE_PATH.write_text("\n".join(lines), encoding="utf-8", newline="\n")
