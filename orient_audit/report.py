"""Deterministic output writers: JSON result, CSV violation manifest, Markdown."""

from __future__ import annotations

import csv
import io
import json
import os

from .audit import STATUS_LABELS


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def render_violations_csv(result: dict) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "violation_id",
            "player_id",
            "violation_type",
            "type_label",
            "clause_id",
            "clause_title",
            "subject_type",
            "subject_id",
            "segment_index",
            "time_start",
            "time_end",
            "first_violation_time",
            "cells_r_c",
            "evidence_id",
        ]
    )
    for v in result["violations"]:
        interval = v.get("time_interval") or [None, None]
        writer.writerow(
            [
                v["violation_id"],
                v["player_id"],
                v["type"],
                v["type_label"],
                v["clause_id"],
                v.get("clause_title", ""),
                v["subject_type"],
                v["subject_id"],
                v.get("segment_index") if v.get("segment_index") is not None else "",
                interval[0] if interval else "",
                interval[1] if interval else "",
                v.get("first_violation_time", ""),
                "|".join(f"[{r},{c}]" for r, c in v.get("cells", [])),
                v["evidence_id"],
            ]
        )
    return buffer.getvalue()


def write_violations_csv(path: str, result: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(render_violations_csv(result))


def _fmt_time(event) -> str:
    if not event:
        return "-"
    time_value = event.get("time")
    if time_value is None:
        return "轨迹结束仍在半径内"
    source = event.get("source", "")
    location = ""
    if "segment_index" in event and event.get("segment_index") is not None:
        location = f"段#{event['segment_index']}"
    elif "sample_index" in event and event.get("sample_index") is not None:
        location = f"采样#{event['sample_index']}"
    param = event.get("t_param")
    param_text = f" t参数={param}" if param is not None else ""
    return f"t={time_value} ({source} {location}{param_text})"


def render_markdown_report(bundle: dict, result: dict, inc_report: dict | None) -> str:
    rules = bundle["rules"]
    lines: list[str] = []
    add = lines.append

    add("# 定向运动成绩卡审核报告")
    add("")
    add(f"- 审核内核: `{result['tool']}` v{result['kernel_version']} (Python 标准库)")
    add(f"- 固定种子: `{result['seed']}`; 结果格式: `{result['format']}`")
    add(
        "- 边界归属声明: 半径边界 `"
        + str(result["boundary_rules"]["radius_boundary"])
        + "` (边界计入); 格网归属 `"
        + str(result["boundary_rules"]["cell_boundary"])
        + "` (半开区间 floor); 有效通过需连续采样 ≥ "
        + str(result["boundary_rules"]["min_consecutive_inside"])
        + " 个; 绕行邻近带宽 = "
        + str(result["boundary_rules"]["skip_proximity_band"])
        + " 格"
    )
    add(
        "- 输入文件 SHA256: "
        + "; ".join(
            f"`{name}`={info['sha256'][:16]}…" for name, info in result["input_files"].items()
        )
    )
    add("")

    add("## 1. 地形与规则装载摘要")
    add("")
    ts = result["terrain_summary"]
    add(
        f"- 栅格: {ts['rows']} 行 × {ts['cols']} 列; 格统计: "
        + ", ".join(f"{k}={v}" for k, v in ts["cell_counts"].items())
    )
    add("- 禁入区分组:")
    for zone in ts["zones"]:
        add(
            f"  - `{zone['zone_id']}` {zone['label']}: {zone['cell_count']} 格, "
            f"条款 `{zone['clause_id']}`"
        )
    add("- 规定通过顺序: " + " → ".join(ts["required_order"]))
    add("- 规则条款:")
    for clause_id, clause in rules["clauses"].items():
        add(f"  - `{clause_id}` {clause['title']}: {clause['text']}")
    add("")

    add("## 2. 空间查询组件自检")
    add("")
    for block in result["spatial_query_demo"]:
        if block["kind"] == "cell_query":
            add("### 整数坐标 → 所属格属性")
            add("")
            add("| 查询坐标 (x,y) | 格 (r,c) | 地形 | 禁入区编号 | 备注 |")
            add("| --- | --- | --- | --- | --- |")
            for item in block["items"]:
                args = item["args"]
                cell = item["result"]
                add(
                    f"| ({args['x']},{args['y']}) | ({cell['r']},{cell['c']}) | "
                    f"{cell['terrain_label']} ({cell['terrain']}) | "
                    f"{cell['zone_id'] or '-'} | {item.get('note', '')} |"
                )
            add("")
        elif block["kind"] == "radius_query":
            add("### 坐标 + 半径 → 半径内格集合 (按 r,c 升序, 边界计入)")
            add("")
            for item in block["items"]:
                args = item["args"]
                add(
                    f"- 查询中心 `({args['x']},{args['y']})` 半径 `{args['radius']}`: "
                    f"{item['cell_count']} 格 -> {item['cells']}"
                )
            add("")
        elif block["kind"] == "error_probe":
            add("### 越界参数 → E_PARA")
            add("")
            for probe in block["items"]:
                raised = probe["raised"]
                add(
                    f"- `{probe['query']}` → `{raised['code']}` "
                    f"object={raised['object_id']} field={raised['field']}: {raised['message']}"
                )
            add("")

    add("## 3. 选手裁决总表")
    add("")
    header = "| 选手 | 标签 | 时间戳单调 | 整体结论 | " + " | ".join(
        cp["cp_id"] for cp in rules["checkpoints"]
    ) + " | 违规数 |"
    separator = "| --- | --- | --- | --- |" + " --- |" * len(rules["checkpoints"]) + " --- |"
    add(header)
    add(separator)
    for player in result["players"]:
        cp_status = {cp["cp_id"]: cp["status"] for cp in player["checkpoints"]}
        row = [
            player["player_id"],
            player["label"],
            "是" if player["timestamp_monotonic"] else "否",
            player["verdict"],
        ] + [cp_status[cp["cp_id"]] for cp in rules["checkpoints"]] + [str(len(player["violations"]))]
        add("| " + " | ".join(row) + " |")
    add("")

    add("## 4. 每人每检查点判定明细")
    add("")
    for player in result["players"]:
        add(f"### {player['player_id']} {player['label']} — 整体结论: {player['verdict']}")
        add("")
        if player["undecidable_reasons"]:
            for reason in player["undecidable_reasons"]:
                add(f"- 无法判定原因 `{reason['code']}`: {reason['message']}")
        add("")
        add("| 检查点 | 顺序 | 状态 | 首次到达 | 离开时刻 | 停留采样区间 | 边界采样 | 最近距离 | 关联违规 |")
        add("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for cp in player["checkpoints"]:
            dwell_text = "-"
            if cp["dwell"]:
                dwell_text = (
                    f"采样#{cp['dwell']['run_start_index']}→#{cp['dwell']['run_end_index']} "
                    f"({cp['dwell']['sample_count']}点, "
                    f"t={cp['dwell']['start_t']}→{cp['dwell']['end_t']})"
                )
            boundary_text = ", ".join(
                f"#{b['index']}(t={b['t']},d²={b['dist_sq']},{b['boundary_attribution']})"
                for b in cp["boundary_samples"]
            ) or "-"
            add(
                f"| {cp['cp_id']} | {cp['order']} | {cp['status']} | "
                f"{_fmt_time(cp['arrival'])} | {_fmt_time(cp['departure'])} | "
                f"{dwell_text} | {boundary_text} | {cp['min_distance_to_center']} | "
                f"{', '.join(cp['violation_ids']) or '-'} |"
            )
        add("")

    add("## 5. 违规事件清单 (按选手编号 + 首次违规时刻稳定排序)")
    add("")
    add("| 违规编号 | 选手 | 类型 | 条款 | 涉事对象 | 时段 | 格坐标 | 依据片段 |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for v in result["violations"]:
        interval = v.get("time_interval") or ["-", "-"]
        cells = ", ".join(f"[{r},{c}]" for r, c in v.get("cells", [])) or "-"
        add(
            f"| {v['violation_id']} | {v['player_id']} | {v['type_label']} | "
            f"`{v['clause_id']}` | {v['subject_id']} | "
            f"t={interval[0]}→{interval[1]} | {cells} | `{v['evidence_id']}` |"
        )
    add("")

    add("## 6. 人工复核依据片段")
    add("")
    for evidence_id, fragment in result["evidence_fragments"].items():
        add(f"### `{evidence_id}` ({fragment['title']})")
        add("")
        add("```text")
        add(fragment["snippet"])
        add("```")
        add("")

    if inc_report is not None:
        add("## 7. 局部修改增量重算比对")
        add("")
        add("| 场景 | 选手 | 编辑 | 重算段位置 | 增量结论 | 全量结论 | 一致 | 首个分歧 |")
        add("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for scenario in inc_report["scenarios"]:
            edit = scenario["edit"]
            edit_desc = edit.get("op", "")
            if edit.get("start_index") is not None:
                edit_desc += f"[{edit.get('start_index')},{edit.get('end_index')}]"
            if edit.get("at_index") is not None:
                edit_desc += f"@{edit.get('at_index')}+{len(edit.get('inserted_points', []))}点"
            scope = scenario["scope"]
            divergence = scenario["first_divergence"]
            add(
                f"| {scenario['scenario']} | {scenario['player_id']} | {edit_desc} | "
                f"{scope['recomputed_segment_positions']} | "
                f"{scenario['incremental_summary']['verdict']} "
                f"{scenario['incremental_summary']['checkpoint_statuses']} | "
                f"{scenario['full_summary']['verdict']} "
                f"{scenario['full_summary']['checkpoint_statuses']} | "
                f"{'是' if scenario['match'] else '否'} | "
                f"{divergence['path'] if divergence else '无'} |"
            )
        add("")
        for scenario in inc_report["scenarios"]:
            stats = scenario["scope"]["cache_stats"]
            add(
                f"- 场景 `{scenario['scenario']}`: 新/重算段位置 "
                f"{scenario['scope']['recomputed_segment_positions']}; "
                f"几何受影响检查点 {scenario['scope'].get('affected_checkpoints') or '无'}; "
                f"段几何计算 {stats['seg_computed']} 次/复用 {stats['seg_reused']} 次; "
                f"检查点圆判定计算 {stats['cpseg_computed']} 次/复用 {stats['cpseg_reused']} 次; "
                f"保留未受影响段判定 {scenario['preserved_judgments']['preserved_segment_count']} 段。"
            )
        add("")

    add("## 8. 复现方式")
    add("")
    add("```bash")
    add("python3 run_audit.py            # 固定种子生成数据 + 全量审核 + 增量比对 + 验收")
    add("python3 -m unittest discover -s tests -v   # 标准库单元/验收测试")
    add("```")
    add("")
    return "\n".join(lines)


def write_markdown_report(path: str, bundle: dict, result: dict, inc_report: dict | None) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    text = render_markdown_report(bundle, result, inc_report)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
