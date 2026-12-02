"""把内核结果渲染为教师可读的 Markdown 报告（内容同样确定性）。"""

from __future__ import annotations

from typing import Any

from . import constants as C


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text if text not in ("", "-0") else "0"
    return str(value)


def render_markdown(result: dict[str, Any]) -> str:
    level = result["level"]
    summary = result["summary"]
    lines: list[str] = []
    lines.append(f"# 机械臂拼装弱网内核报告 · {level['level_id']}")
    lines.append("")
    lines.append(f"- 关卡：{level['name']}（时间窗 "
                 f"[{level['time_window']['start_tick']}, "
                 f"{level['time_window']['end_tick']}] tick，"
                 f"固定步长 {_fmt(level['step_deg'])}°/tick）")
    lines.append(f"- 种子：`{result['run']['seed']}`；输入目录：`{result['run']['input_dir']}`")
    lines.append(f"- 内核：{result['kernel']['name']} v{result['kernel']['version']}"
                 "（仅 Python 标准库，重复运行逐字节一致）")
    lines.append("")

    lines.append("## 1. 总体汇总")
    lines.append("")
    lines.append(f"- 学员数：{summary['student_count']}；指令总数："
                 f"{summary['command_total']}；合法进入预测："
                 f"{summary['command_accepted']}；被拒指令："
                 f"{summary['commands_with_rejections']} 条（拒绝条目 "
                 f"{summary['rejection_entries']} 条）")
    counts = summary["rejection_counts"]
    lines.append("- 业务拒绝计数：" + "，".join(
        f"{code}={counts.get(code, 0)}" for code in C.REJECTION_CODES
    ))
    lines.append(f"- 拼装完成：{summary['completed_count']} 人；未完成："
                 f"{summary['not_completed_count']} 人（判定仅依据权威快照）")
    lines.append(f"- 回滚重演 E_REPLAY 学员："
                 f"{summary['replay_error_student_count']} 人；"
                 f"残差超限学员：{summary['residual_exceed_student_count']} 人；"
                 f"重演全一致学员：{summary['all_consistency_students']} 人")
    hole_counts = summary["hole_disposition_counts"]
    lines.append("- 输入空洞处置：等待 "
                 f"{hole_counts.get(C.HOLE_WAITING, 0)}，"
                 f"保持末位目标补齐 {hole_counts.get(C.HOLE_FILLED, 0)}，"
                 f"残差闸门降级等待 {hole_counts.get(C.HOLE_DOWNGRADED, 0)}")
    lines.append("")

    lines.append("## 2. 非法指令拒绝清单（按业务码分组）")
    lines.append("")
    for code in C.REJECTION_CODES:
        entries = result["rejected_commands_by_code"].get(code, [])
        lines.append(f"### {code}（{len(entries)} 条）")
        lines.append("")
        if not entries:
            lines.append("- 无")
            lines.append("")
            continue
        lines.append("| 学员 | 被拒指令（下标/第N条） | 指令 seq/tick | 首个冲突指令 | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for entry in entries:
            command = entry["command"]
            first = entry["first_conflict_command"]
            lines.append(
                f"| {entry['student_id']} | "
                f"#{entry['command_index']}（第{entry['command_index'] + 1}条） | "
                f"seq={command['seq']} / tick={command['tick']} | "
                f"{first['student_id']} #{first['command_index']}"
                f"（第{first['command_index'] + 1}条） "
                f"seq={first['seq']} tick={first['tick']} | "
                f"{entry['message']} |"
            )
        lines.append("")

    lines.append("## 3. 学员判定与网络偏差明细")
    lines.append("")
    for student in result["students"]:
        completion = student["completion"]
        residuals = student["residuals"]
        consistency = student["consistency"]
        lines.append(f"### {student['student_id']} {student['name']}")
        lines.append("")
        verdict = "✅ 完成" if completion["completed"] else "❌ 未完成"
        lines.append(
            f"- 拼装判定：**{verdict}**；判定基准：权威快照 "
            f"`{completion['basis']['snapshot_id']}` @ tick "
            f"{completion['basis']['tick']}（仅权威状态，不受预测抖动影响）"
        )
        if completion["first_failing_joint"]:
            failing = completion["first_failing_joint"]
            lines.append(
                f"- 首个未达标关节：`{failing['joint_id']}`"
                f"（{failing['joint_name']}），角度 "
                f"{_fmt(failing['angle_deg'])}，容忍区间 "
                f"[{_fmt(failing['lower_deg'])}, {_fmt(failing['upper_deg'])}]，"
                f"边界差值 {_fmt(failing['boundary_delta_deg'])}，"
                f"超出距离 {_fmt(failing['outside_distance_deg'])}"
            )
        else:
            lines.append("- 全部关节均落在目标容忍闭区间内（端点包含）")

        lines.append("")
        lines.append("| 关节 | 目标 | 容忍± | 区间 | 权威角度 | 判定 | 边界差值 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for evidence in completion["joint_evidence"]:
            mark = "达标" if evidence["inside"] else f"未达标({evidence['side']})"
            lines.append(
                f"| {evidence['joint_id']} | {_fmt(evidence['target_deg'])} | "
                f"{_fmt(evidence['tol_deg'])} | "
                f"[{_fmt(evidence['lower_deg'])}, {_fmt(evidence['upper_deg'])}] | "
                f"{_fmt(evidence['angle_deg'])} | {mark} | "
                f"{_fmt(evidence['boundary_delta_deg'])} |"
            )
        lines.append("")

        if student["holes"]:
            lines.append("**输入空洞处置**")
            lines.append("")
            lines.append("| 空洞 | 起点 | 终点 | 长度 | 策略 | 处置 | 补齐来源 | 相邻残差闸门 |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
            for hole in student["holes"]:
                gate = hole["adjacent_gate"]
                gate_text = (
                    "未检查（短洞等待）"
                    if not gate["checked"]
                    else f"max={_fmt(gate['max_adjacent_delta_deg'])}≤"
                         f"{_fmt(gate['limit_deg'])}? {'通过' if gate['passed'] else '未通过→降级'}"
                )
                lines.append(
                    f"| {hole['hole_id']} | {hole['start_tick']} | "
                    f"{hole['end_tick']} | {hole['length_ticks']} | "
                    f"{hole['policy']} | {hole['disposition']} | "
                    f"{hole['fill_source'] or '-'} | {gate_text} |"
                )
            lines.append("")

        max_res = residuals["max_residual"]
        if max_res is None:
            lines.append("- 残差统计：无权威对照时刻")
        else:
            lines.append(
                f"- 预测残差（仅权威对照 tick）：最大残差 "
                f"{_fmt(max_res['value_deg'])}° @ tick {max_res['tick']} "
                f"关节 `{max_res['joint']}`；残差上限 "
                f"{_fmt(residuals['limit_deg'])}°；对照时刻 "
                f"{residuals['comparison_ticks']}"
            )
            if residuals["exceed_periods"]:
                for period in residuals["exceed_periods"]:
                    lines.append(
                        f"  - 超限时段 tick "
                        f"[{period['start_tick']}, {period['end_tick']}]"
                        f"（对照点 {period['confirmation_ticks']}），峰值 "
                        f"{_fmt(period['peak_value_deg'])}° @ tick "
                        f"{period['peak_tick']} 关节 `{period['peak_joint']}`"
                    )
            else:
                lines.append("  - 无残差超过上限的时段")

        if consistency["all_consistent"]:
            lines.append(
                f"- 回滚重放一致性：{consistency['confirmation_count']} 个确认时刻"
                f"全部在重演容差 {_fmt(consistency['replay_tol_deg'])}° 内一致"
            )
        else:
            first = consistency["first_inconsistency"]
            lines.append(
                f"- 回滚重放一致性：**存在不一致**（"
                f"{consistency['inconsistent_count']}/"
                f"{consistency['confirmation_count']} 个确认时刻）；首次不一致 "
                f"tick={first['tick']} 字段 `{first['field']}`，重演 "
                f"{_fmt(first['replay_angle_deg'])} vs 权威 "
                f"{_fmt(first['authoritative_angle_deg'])}，偏差 "
                f"{_fmt(first['abs_delta_deg'])}° → E_REPLAY"
            )
            for error in student["replay_errors"]:
                worst = error["worst"]
                lines.append(
                    f"  - E_REPLAY 最大偏差：tick {worst['tick']} 关节 "
                    f"`{worst['joint']}`，差值 {_fmt(worst['delta_deg'])}°"
                )
        lines.append("")

    lines.append("## 4. 复现方式")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 generate_sample.py --seed 20261203 --out data/sample")
    lines.append("python3 run_kernel.py --input data/sample --output results/result.json")
    lines.append("python3 -m unittest discover -s tests -v")
    lines.append("```")
    lines.append("")
    return "\n".join(lines) + "\n"
