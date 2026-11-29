"""Text and JSON artifact writers."""

import json
import os

from .astronomy import format_minute


def write_json(path, value):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_text(path, text):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
        if not text.endswith("\n"):
            handle.write("\n")


def _number(value, digits=2):
    return "{:.{}f}".format(float(value), digits)


def _signed(value, digits=2):
    return "{:+.{}f}".format(float(value), digits)


def _label(category):
    return {
        "time_conflict": "时序冲突",
        "invisible": "天体不可见",
        "field_miss": "视场偏离",
        "execution_error": "操作错误",
        "sequence_incomplete": "序列缺失",
    }.get(category, category)


def _step_time(step):
    if step.get("operation") == "observe" and step.get("schedule"):
        return step["schedule"].get("observed_time")
    return step.get("state_after", {}).get("time_text")


def _timetable_entry(config, station_id):
    timetable = config.get("timetable", {})
    if isinstance(timetable, dict):
        return timetable.get(station_id, {})
    if isinstance(timetable, list):
        for entry in timetable:
            if entry.get("station_id") == station_id:
                return entry
    return {}


def build_text_report(
    config,
    baseline_result,
    full_result,
    incremental_result,
    incremental_report,
    output_dir,
):
    lines = []
    metadata = config.get("metadata", {})
    lines.append("天文馆夜间观星导览推演报告")
    lines.append("=" * 40)
    lines.append("种子: {}".format(config.get("seed")))
    lines.append("观测日期: {}".format(metadata.get("night_date")))
    lines.append("时间基准: {}".format(metadata.get("time_basis")))
    lines.append("天体可见阈值: {}".format(metadata.get("visibility_formula")))
    lines.append("视场规则: {}".format(metadata.get("fov_rule")))
    lines.append(
        "归因优先级: {}（每步只保留一个主归因）".format(
            " > ".join(metadata.get("attribution_priority", []))
        )
    )
    lines.append("")

    lines.append("一、输入摘要")
    lines.append("-" * 40)
    for station in config.get("stations", []):
        station_id = station.get("station_id")
        schedule = _timetable_entry(config, station_id)
        lines.append(
            "{} {} | 朝向 az {:.2f}° alt {:.2f}° | 视场半角 {:.2f}° | "
            "开放 {}–{} | 必需目标 {}".format(
                station_id,
                station.get("name"),
                float(station.get("base_azimuth_deg", 0.0)),
                float(station.get("base_altitude_deg", 0.0)),
                float(station.get("fov_half_angle_deg", 0.0)),
                format_minute(schedule.get("open_minute", 0)),
                format_minute(schedule.get("close_minute", 0)),
                ",".join(station.get("required_targets", [])),
            )
        )
    lines.append("")

    lines.append("二、逐步骤轨迹（基线全量推演）")
    lines.append("-" * 40)
    lines.append(
        "步骤 | 操作 | 站点 | 目标 | 时刻 | 状态 | 主归因"
    )
    for step in baseline_result.get("steps", []):
        attribution = step.get("attribution") or {}
        lines.append(
            "{:>4} | {:<7} | {:<9} | {:<4} | {:<5} | {:<14} | {}".format(
                step.get("step_id"),
                step.get("operation"),
                step.get("station_id") or "-",
                step.get("target_id") or "-",
                _step_time(step) or "-",
                step.get("status"),
                _label(attribution.get("category")) if attribution else "-",
            )
        )
    lines.append("")

    lines.append("三、观测步骤判定明细")
    lines.append("-" * 40)
    for step in baseline_result.get("steps", []):
        if step.get("operation") != "observe":
            continue
        if step.get("error"):
            lines.append(
                "步骤 {} 错误: {}".format(
                    step.get("step_id"),
                    step["error"].get("message"),
                )
            )
            continue
        target = step["target"]
        pointing = step["pointing"]
        schedule = step["schedule"]
        lines.append(
            "步骤 {} | {} → {} | {} ({}) | 距角误差 az {}, alt {}".format(
                step["step_id"],
                step["station_id"],
                step["target_id"],
                target.get("name"),
                target.get("constellation"),
                _signed(pointing["azimuth_delta_deg"]),
                _signed(pointing["altitude_delta_deg"]),
            )
        )
        lines.append(
            "  时刻 {}；站点窗口 {}–{}；LST {:.3f}°；纬经度 ({:.4f}, {:.4f})".format(
                schedule["observed_time"],
                schedule["open_time"],
                schedule["close_time"],
                target["local_sidereal_time_deg"],
                target["latitude_deg"],
                target["longitude_deg"],
            )
        )
        lines.append(
            "  天体 RA {:.3f}° ({:.3f}h), Dec {:.3f}°；地平高度 {:.3f}°，方位 {:.3f}°".format(
                target["ra_deg"],
                target["ra_hours"],
                target["dec_deg"],
                target["altitude_deg"],
                target["azimuth_deg"],
            )
        )
        lines.append(
            "  可见阈值 {:.3f}°（星等 {:.2f}）；实际指向 az {:.3f}°, alt {:.3f}°；视场半角 {:.2f}°".format(
                target["visibility_threshold_deg"],
                target["magnitude"],
                pointing["azimuth_deg"],
                pointing["altitude_deg"],
                pointing["fov_half_angle_deg"],
            )
        )
        lines.append(
            "  判定: 窗口={}, 可见={}, 视场内={}, 命中={}".format(
                "是" if step["checks"]["schedule_ok"] else "否",
                "是" if step["checks"]["visible"] else "否",
                "是" if step["checks"]["in_fov"] else "否",
                "是" if step["checks"]["hit"] else "否",
            )
        )
        if target.get("altitude_basis"):
            lines.append("  高度依据: {}".format(target["altitude_basis"]["statement"]))
        if pointing.get("overshoot_components"):
            lines.append(
                "  超界分量: {}".format(
                    ", ".join(pointing["overshoot_components"])
                )
            )
        if step.get("attribution"):
            attribution = step["attribution"]
            lines.append(
                "  主归因: {}；候选: {}；说明: {}".format(
                    _label(attribution["category"]),
                    ", ".join(
                        _label(item)
                        for item in attribution.get("candidate_categories", [])
                    ),
                    attribution.get("reason"),
                )
            )
        lines.append("")

    lines.append("四、失败与阻断")
    lines.append("-" * 40)
    if not baseline_result.get("failures"):
        lines.append("无失败步骤。")
    for failure in baseline_result.get("failures", []):
        lines.append(
            "步骤 {} {} {} | 主归因 {} | 候选 {} | {}".format(
                failure["step_id"],
                failure["operation"],
                failure["station_id"],
                _label(failure["category"]),
                ",".join(_label(item) for item in failure["candidate_categories"]),
                failure["reason"],
            )
        )
    if baseline_result.get("errors"):
        lines.append("")
        for error in baseline_result["errors"]:
            lines.append(
                "步骤 {} 操作错误 [{}]: {}".format(
                    error["step_id"],
                    error["code"],
                    error["message"],
                )
            )
    lines.append("")
    lines.append("站点完成情况:")
    for station_id, station_result in baseline_result.get(
        "station_results",
        {},
    ).items():
        lines.append(
            "  {} | 命中 {}/{} | 阻断={} | 类型={} | 阻断性质={} | 复合成因={} | 步骤={}".format(
                station_id,
                station_result["hit_count"],
                len(station_result["required_targets"]),
                station_result["blocked"],
                ",".join(_label(item) for item in station_result["block_types"])
                or "-",
                station_result["block_kind"] or "-",
                station_result.get("composite_cause") or "-",
                station_result["blocking_steps"] or "-",
            )
        )
    overall = baseline_result.get("overall", {})
    lines.append(
        "整体: {}；阻断站点 {} 个；复合阻断 {}；单一阻断 {}；失败步骤 {}；操作错误 {}".format(
            "可完成" if overall.get("complete") else "不可完成",
            overall.get("blocked_station_count", 0),
            ",".join(overall.get("composite_blocking_stations", [])) or "-",
            ",".join(overall.get("single_blocking_stations", [])) or "-",
            overall.get("failure_count", 0),
            overall.get("error_count", 0),
        )
    )
    lines.append("")

    lines.append("五、增量重算一致性")
    lines.append("-" * 40)
    modification = incremental_report.get("modification") or {}
    if modification:
        if modification.get("field") in ("open_minute", "close_minute"):
            delta_value = modification.get(
                "delta_minutes",
                modification.get("delta", "-"),
            )
        else:
            delta_value = modification.get(
                "delta_deg",
                modification.get("delta", "-"),
            )
        lines.append(
            "修改: 站点 {} 字段 {}，增量 {}，新值 {}".format(
                modification.get("station_id"),
                modification.get("field"),
                delta_value,
                modification.get("new_value", "-"),
            )
        )
    else:
        lines.append("修改: 无（空闭包一致性检查）")
    closure = incremental_report.get("dependency_closure", {})
    lines.append(
        "闭包策略: {}；受影响闭包: {}；未受影响: {}".format(
            closure.get("strategy", "-"),
            ",".join(closure.get("affected_stations", [])) or "-",
            ",".join(closure.get("unaffected_stations", [])) or "-",
        )
    )
    execution = incremental_report.get("incremental_execution", {})
    lines.append(
        "复用步骤: {}；重算步骤: {}".format(
            execution.get("reused_steps", []),
            execution.get("recomputed_steps", []),
        )
    )
    comparison = incremental_report.get("comparison", {})
    lines.append(
        "比对: 站点 {} 个，字段 {} 个，不一致 {} 个；首个不一致站点: {}".format(
            comparison.get("compared_station_count", 0),
            comparison.get("compared_field_count", 0),
            comparison.get("mismatch_field_count", 0),
            comparison.get("first_inconsistent_station") or "无",
        )
    )
    lines.append(
        "增量与全量一致: {}".format(
            "是" if incremental_report.get("incremental_matches_full") else "否"
        )
    )
    if comparison.get("first_inconsistency"):
        lines.append(
            "首个不一致字段: {}；全量={!r}；增量={!r}".format(
                comparison["first_inconsistency"].get("field"),
                comparison["first_inconsistency"].get("full_value"),
                comparison["first_inconsistency"].get("incremental_value"),
            )
        )
    lines.append("")
    lines.append("修改后全量整体: {}".format(
        "可完成" if full_result.get("overall", {}).get("complete") else "不可完成"
    ))
    lines.append("修改后增量整体: {}".format(
        "可完成"
        if incremental_result.get("overall", {}).get("complete")
        else "不可完成"
    ))
    lines.append("")
    lines.append("输出目录: {}".format(os.path.abspath(output_dir)))
    lines.append("结构化文件: input.json, trajectory.json, summary.json, attribution.json, incremental_report.json, result.json")
    return "\n".join(lines)
