"""报告渲染与产物写出：JSON 全量结果、Markdown 可读报告、canonical 摘要校验值。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .kernel import canonical_bytes, canonical_checksum


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = []
        for value in row:
            text = "" if value is None else str(value)
            text = text.replace("|", "\\|").replace("\n", " ")
            cells.append(text)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def render_markdown(bundle: dict[str, Any]) -> str:
    checksum = canonical_checksum(bundle)
    lines: list[str] = []
    add = lines.append

    add("# 共享 GPU 分子推理归因报告")
    add("")
    add(f"- 结果束 schema：`{bundle['schema_version']}`；固定种子：`{bundle['seed']}`；"
        f"通信窗长：`{bundle['window_ms']}ms`")
    add(f"- 摘要校验值 SHA256：`{checksum}`（对 `canonical_bundle.json` 的 canonical 字节计算）")
    add(f"- 策略阈值：模型排队+通信瓶颈 `{bundle['policy']['model_qc_bottleneck_ms']}ms`；"
        f"设备三段总时长瓶颈 `{bundle['policy']['device_total_bottleneck_ms']}ms`；"
        f"通信突增比值 `{bundle['policy']['surge_ratio_threshold']}`")
    add("")

    counts = bundle["counts"]
    add("## 1. 运行计数")
    add("")
    add(_table(["项目", "数量"], [
        ["设备台账", counts["devices"]],
        ["模型", counts["models"]],
        ["批次时间片/占用证据行", counts["time_slices"]],
        ["请求 / 区间分解", f"{counts['requests']} / {counts['decompositions']}"],
        ["显存算力采样", counts["mem_samples"]],
        ["通信窗 / 链路记录", f"{counts['comm_windows']} / {counts['comm_records']}"],
        ["区间不一致请求", counts["inconsistent_requests"]],
        ["显存边界标记", counts["memory_markers"]],
        ["通信突增窗", counts["comm_hotspots"]],
        ["统一标记", counts["markers"]],
        ["建议条数", counts["recommendations"]],
    ]))
    add("")

    add("## 2. 请求三区间分解（按完成时刻、请求标识稳定排序）")
    add("")
    add("切分边界为请求所在批次时间片的开算/结束时刻；`区间序号` 即 `IVL-#####`，"
        "`占用证据行` 为设备占用证据 `OCC-EVID-####`。")
    add("")
    rows = []
    for d in bundle["decompositions"]:
        rows.append([
            d["interval_id"], d["request_id"], d["model_id"], d["device_id"],
            d["arrival_ms"], d["slice_start_ms"], d["slice_end_ms"], d["completion_ms"],
            d["queue_ms"], d["compute_ms"], d["comm_ms"], d["total_latency_ms"],
            "一致" if d["consistent"] else f"不一致({d['delta_ms']:+d})",
            f"{d['slice_label']} / {d['evidence_id']}",
        ])
    add(_table(["区间序号", "请求标识", "模型", "设备", "到达", "开算", "结束", "完成",
                "排队ms", "计算ms", "通信ms", "总延迟ms", "核对", "时间片/证据行"], rows))
    add("")

    add("## 3. 区间不一致明细（不静默修正）")
    add("")
    if bundle["inconsistent_requests"]:
        rows = []
        for item in bundle["inconsistent_requests"]:
            rows.append([
                item["interval_id"], item["request_id"], item["model_id"],
                f"排{item['queue_ms']}+算{item['compute_ms']}+通{item['comm_ms']}="
                f"{item['segment_sum_ms']}",
                item["total_latency_ms"], f"{item['delta_ms']:+d}", item["detail"],
            ])
        add(_table(["区间序号", "请求", "模型", "三段明细", "记录总延迟", "差额", "说明"], rows))
    else:
        add("无区间不一致请求：全部请求满足 排队+计算+通信=总延迟。")
    add("")

    add("## 4. 模型维度瓶颈汇总（排序键：排队+通信之和，降序；同键按模型标识字典序）")
    add("")
    rows = []
    for r in bundle["model_summary"]:
        rows.append([
            r["rank"], r["model_id"], r["device_id"], r["request_count"],
            r["queue_ms"], r["compute_ms"], r["comm_ms"], r["queue_comm_ms"],
            r["total_three_segment_ms"], r["mem_boundary"],
            "是" if r["bottleneck"] else "否",
        ])
    add(_table(["排名", "模型标识", "设备", "请求数", "排队ms", "计算ms", "通信ms",
                "排队+通信ms", "三段合计ms", "显存边界", "瓶颈标记"], rows))
    add("")

    add("## 5. 设备维度瓶颈汇总（排序键：三段时长之和，降序；同键按设备标识字典序）")
    add("")
    rows = []
    for r in bundle["device_summary"]:
        rows.append([
            r["rank"], r["device_id"], r["node_id"], r["gpu_model"], r["mem_quota_mb"],
            r["request_count"], r["queue_ms"], r["compute_ms"], r["comm_ms"],
            r["total_three_segment_ms"],
            "是" if r["bottleneck"] else "否",
        ])
    add(_table(["排名", "设备标识", "节点", "型号", "显存配额MB", "请求数", "排队ms",
                "计算ms", "通信ms", "三段合计ms", "瓶颈标记"], rows))
    add("")

    add("## 6. 显存配额边界标记（峰值恰好等于 / 严格超过）")
    add("")
    if bundle["memory_markers"]:
        rows = []
        for m in bundle["memory_markers"]:
            rows.append([
                m["marker_seq"], m["model_id"], m["device_id"], m["boundary"],
                m["peak_mb"], m["quota_mb"], f"{m['overage_mb']:+d}",
                m["over_time_ms"], m["sample_id"], m["compute_util_pct_at_peak"],
            ])
        add(_table(["序号", "模型", "设备", "边界类型", "峰值MB", "配额MB", "超限幅度MB",
                    "超限逻辑时刻ms", "峰值样本行", "峰值算力利用率%"], rows))
    else:
        add("无显存边界标记。")
    add("")

    add("## 7. 跨设备通信突增热点（本窗/前窗比值 ≥ 阈值）")
    add("")
    if bundle["comm_hotspots"]:
        rows = []
        for h in bundle["comm_hotspots"]:
            rows.append([
                h["hotspot_seq"], h["window_id"], f"{h['window_start_ms']}-{h['window_end_ms']}",
                h["prev_window_id"], h["prev_traffic_mb"], h["traffic_mb"], h["ratio"],
                h["threshold"], ", ".join(h["associated_model_ids"]) or "（无）",
            ])
        add(_table(["序号", "突增窗", "窗区间ms", "前窗", "前窗流量MB", "本窗流量MB",
                    "比值", "阈值", "窗内通信等待关联模型"], rows))
    else:
        add("未检出通信突增窗。")
    add("")

    add("## 8. 配额缩减 / 设备迁移建议（每条附带证据行标识）")
    add("")
    for rec in bundle["recommendations"]:
        add(f"### {rec['rec_seq']}. `{rec['rec_id']}` {rec['title']}")
        add("")
        add(f"- 动作：`{rec['action']}`；对象类型：{rec['subject_type']}；"
            f"对象：`{rec['subject_id']}`；优先级：{rec['priority']}")
        if rec.get("suggested_reduction_pct") is not None:
            add(f"- 建议并发配额下调：约 {rec['suggested_reduction_pct']}%")
        if rec.get("target_device_id"):
            add(f"- 建议迁移目标设备：`{rec['target_device_id']}`"
                + (f"（主因模型 `{rec.get('primary_model_id')}`）" if rec.get("primary_model_id") else ""))
        add(f"- 依据：{rec['rationale']}")
        evidence_text = "；".join(f"`{e['ref']}`（{e['detail']}）" for e in rec["evidence_detail"])
        add(f"- 证据行：{evidence_text}")
        add("")

    add("## 9. 覆盖核对（被标记模型/设备必须全部有建议，且不新增无标记对象）")
    add("")
    cov = bundle["coverage"]
    add(_table(["口径", "集合"], [
        ["被标记模型", ", ".join(cov["marked_model_ids"]) or "（无）"],
        ["已给建议模型", ", ".join(cov["recommended_model_ids"]) or "（无）"],
        ["遗漏模型", ", ".join(cov["missing_model_ids"]) or "无"],
        ["被标记设备", ", ".join(cov["marked_device_ids"]) or "（无）"],
        ["已给迁移建议设备", ", ".join(cov["recommended_device_ids"]) or "（无）"],
        ["遗漏设备", ", ".join(cov["missing_device_ids"]) or "无"],
        ["覆盖完整", "是" if cov["complete"] else "否"],
    ]))
    add("")
    add(f"---\n本报告由 `attribution` 内核基于固定种子 `{bundle['seed']}` 离线生成，"
        f"无外部服务依赖；摘要校验值 `{checksum}` 可由 SQLite 重载结果束复算。")
    return "\n".join(lines) + "\n"


def write_report_files(out_dir: str | Path, bundle: dict[str, Any]) -> dict[str, str]:
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    checksum = canonical_checksum(bundle)
    canonical = canonical_bytes(bundle)

    report_json = out_path / "attribution_report.json"
    report_json.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8")

    canonical_path = out_path / "canonical_bundle.json"
    canonical_path.write_bytes(canonical)

    checksum_path = out_path / "summary_checksum.txt"
    checksum_path.write_text(
        f"SHA256 {checksum}\n"
        f"artifact=canonical_bundle.json\n"
        f"seed={bundle['seed']} schema={bundle['schema_version']}\n"
        f"reload_verification=reload_verification.json\n",
        encoding="utf-8")

    md_path = out_path / "attribution_report.md"
    md_path.write_text(render_markdown(bundle), encoding="utf-8")

    return {
        "report_json": str(report_json),
        "canonical_json": str(canonical_path),
        "checksum_txt": str(checksum_path),
        "markdown": str(md_path),
        "checksum": checksum,
    }
