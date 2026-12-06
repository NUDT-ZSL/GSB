"""离线分析全流程：解析 -> 模板归并 -> 频次突变 -> 异常序列 -> 持久化/报告。"""

import json
import os

from . import generator, parser, sequences, stats, storage, templates
from .config import (
    BURST_MEAN_MULTIPLIER,
    BUCKET_MS,
    DEVICES,
    LCP_MIN,
    MAX_EVENT_GAP_MS,
    MAX_TOPO_DISTANCE,
    SIMILARITY_THRESHOLD,
    WINDOW_MS,
)


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def run(seed, count, out_dir, burst_count=None):
    """运行完整演示流程，返回所有产物路径与结论摘要。"""
    os.makedirs(out_dir, exist_ok=True)
    log_path, manifest_path = generator.generate(
        seed, count, out_dir, burst_count=burst_count)

    with open(log_path, encoding="utf-8") as handle:
        raw_lines = handle.read().splitlines()

    events, errors = parser.parse_lines(raw_lines)
    boundary_lines = {
        record["line_no"]
        for record in _load_manifest(manifest_path)["records"]
        if record["tag"] == "boundary_pair"
    }
    for event in events:
        event["boundary"] = event["line_no"] in boundary_lines
    template_list, merge_evidence, split_records = templates.build_templates(events)
    template_stats, bursts = stats.compute_statistics(
        events, template_list, merge_evidence)
    anomaly_sequences = sequences.locate_sequences(
        events, bursts, merge_evidence, template_stats)

    event_template = {
        item["event_id"]: item["template_id"] for item in merge_evidence
    }
    for event in events:
        event["template_id"] = event_template[event["event_id"]]
        event["concept_id"] = event["_concept_id"]
        event["signature"] = event["_signature"]

    meta = {
        "seed": seed,
        "requested_count": count,
        "burst_count_param": burst_count,
        "raw_line_count": len(raw_lines),
        "parsed_event_count": len(events),
        "parse_error_count": len(errors),
        "template_count": len(template_list),
        "burst_count": len(bursts),
        "sequence_count": len(anomaly_sequences),
        "bucket_ms": BUCKET_MS,
        "similarity_threshold": SIMILARITY_THRESHOLD,
        "lcp_min": LCP_MIN,
        "burst_mean_multiplier": BURST_MEAN_MULTIPLIER,
        "window_ms": WINDOW_MS,
        "max_event_gap_ms": MAX_EVENT_GAP_MS,
        "max_topo_distance": MAX_TOPO_DISTANCE,
    }

    paths = {
        "log": log_path,
        "manifest": manifest_path,
        "templates": os.path.join(out_dir, "templates.json"),
        "stats": os.path.join(out_dir, "frequency_stats.json"),
        "bursts": os.path.join(out_dir, "bursts.json"),
        "sequences": os.path.join(out_dir, "anomaly_sequences.json"),
        "errors": os.path.join(out_dir, "parse_errors.json"),
        "report": os.path.join(out_dir, "location_report.md"),
        "db": os.path.join(out_dir, "analysis.sqlite3"),
    }

    _write_json(paths["templates"], {
        "thresholds": {
            "similarity_threshold": SIMILARITY_THRESHOLD,
            "lcp_min": LCP_MIN,
            "burst_mean_multiplier": BURST_MEAN_MULTIPLIER,
        },
        "templates": template_list,
        "merge_evidence": merge_evidence,
        "split_records": split_records,
    })
    _write_json(paths["stats"], {
        "bucket_ms": BUCKET_MS,
        "statistics": template_stats,
    })
    _write_json(paths["bursts"], {"bursts": bursts})
    _write_json(paths["sequences"], {"sequences": anomaly_sequences})
    _write_json(paths["errors"], {"errors": errors})

    report_text = render_report(
        meta, errors, template_list, split_records, template_stats,
        bursts, anomaly_sequences)
    with open(paths["report"], "w", encoding="utf-8", newline="\n") as handle:
        handle.write(report_text)

    if os.path.exists(paths["db"]):
        os.remove(paths["db"])
    storage.persist(paths["db"], {
        "meta": meta,
        "devices": DEVICES,
        "errors": errors,
        "events": events,
        "templates": template_list,
        "merge_evidence": merge_evidence,
        "split_records": split_records,
        "stats": template_stats,
        "bursts": bursts,
        "sequences": anomaly_sequences,
        "bucket_ms": BUCKET_MS,
    })

    return {
        "paths": paths,
        "meta": meta,
        "events": events,
        "errors": errors,
        "templates": template_list,
        "merge_evidence": merge_evidence,
        "split_records": split_records,
        "stats": template_stats,
        "bursts": bursts,
        "sequences": anomaly_sequences,
    }


def _load_manifest(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def render_report(meta, errors, template_list, split_records,
                  template_stats, bursts, anomaly_sequences):
    """生成可复核的 Markdown 定位报告。"""
    lines = [
        "# 变电站异构日志异常定位报告",
        "",
        "## 1. 运行参数与统计口径",
        "",
        f"- 固定种子：{meta['seed']}；请求行数：{meta['requested_count']}",
        f"- 原始行数：{meta['raw_line_count']}；解析成功：{meta['parsed_event_count']}；"
        f"解析失败：{meta['parse_error_count']}",
        f"- 时间桶长度：{meta['bucket_ms']}ms；模板相似度阈值：{meta['similarity_threshold']}；"
        f"公共前缀下限：{meta['lcp_min']}",
        f"- 突变口径：单桶计数 >= 5 且 > 历史桶均值 × {meta['burst_mean_multiplier']}",
        f"- 序列窗口：{meta['window_ms']}ms；最大事件间隔：{meta['max_event_gap_ms']}ms；"
        f"最大拓扑距离：{meta['max_topo_distance']}",
        "",
        "## 2. 解析失败行（逐字段定位，未参与任何结论）",
        "",
    ]
    if errors:
        for error in errors:
            lines.append(
                f"- 第 {error['line_no']} 行 字段 {error['field']}"
                f"（第 {error['position']} 段，原值 `{error['raw_value']}`）：{error['error']}"
            )
    else:
        lines.append("- 无")

    lines.extend(["", "## 3. 模板库与分合边界", ""])
    for template in template_list:
        lines.append(
            f"- {template['template_id']} 概念={template['concept_id']} "
            f"来源装置={','.join(template['device_ids'])} "
            f"成员数={len(template['member_event_ids'])} "
            f"签名=`{' '.join(template['signature'])}`"
        )
    lines.extend(["", "### 歧义拆分记录", ""])
    if split_records:
        for split in split_records:
            lines.append(
                f"- 事件 {split['event_id']} 与 {split['template_id']} 未合并："
                f"概念 {split['event_concept']} != {split['template_concept']}，"
                f"Jaccard={split['jaccard']}，LCP={split['lcp']}"
            )
    else:
        lines.append("- 无")

    lines.extend(["", "## 4. 频次突变标记", ""])
    if bursts:
        for burst in bursts:
            lines.append(
                f"- {burst['template_id']}（{burst['concept_id']}）桶 "
                f"{burst['bucket_index']} 计数 {burst['count']}，"
                f"历史均值 {burst['historical_mean']}：{burst['criterion']}"
            )
    else:
        lines.append("- 无频次突变")

    lines.extend(["", "## 5. 异常事件序列与定位依据", ""])
    if not anomaly_sequences:
        lines.append("- 无满足证据约束的异常序列")
    for sequence in anomaly_sequences:
        lines.extend([
            f"### {sequence['sequence_id']} 触发模板 {sequence['burst_template_id']}"
            f"（{sequence['concept_id']}）",
            "",
            f"- 锚点事件：{sequence['anchor_event_id']}；时间桶：{sequence['bucket_index']}；"
            f"突变依据：{sequence['burst_criterion']}",
            f"- 涉及装置：{', '.join(sequence['involved_devices'])}；"
            f"窗口 {sequence['window_start_ms']}~{sequence['window_end_ms']}ms；"
            f"序列评分：{sequence['score']}",
            "- 串接过程：",
        ])
        for detail in sequence["events"]:
            lines.append(
                f"  - {detail['event_id']} 装置={detail['device_id']} "
                f"等级={detail['severity_label']}(权重{detail['severity_weight']}) "
                f"距锚点={detail['delta_ms_from_anchor']}ms "
                f"拓扑距离={detail['topo_distance']}：{detail['chain_reason']}"
            )
        if sequence["excluded_inspections"]:
            lines.append("- 巡检模板排除说明：")
            for excluded in sequence["excluded_inspections"]:
                lines.append(
                    f"  - {excluded['event_id']}（{excluded['device_id']}，"
                    f"{excluded['template_id']}）：{excluded['reason']}"
                )
        lines.append("")

    lines.append("## 6. 复核入口")
    lines.append("")
    lines.append(
        "- SQLite：`analysis.sqlite3`，可按 sequence_id / event_id 关联 "
        "templates、bucket_stats、sequence_events 全表回看依据。"
    )
    lines.append("- 本报告所有编号均可在 JSON 产物与 SQLite 中交叉检索。")
    lines.append("")
    return "\n".join(lines)
