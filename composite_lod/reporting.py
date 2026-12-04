from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

import numpy as np


CSV_COLUMNS = [
    "round_id",
    "round_label",
    "threshold_px",
    "frame_index",
    "frame_name",
    "layer_id",
    "layer_name",
    "raw_selected_level",
    "selected_level",
    "selection_reason",
    "selected_screen_error_px",
    "raw_selected_screen_error_px",
    "threshold_used_px",
    "view_depth_world",
    "projection_scale_px_per_world",
    "damage_active",
    "damage_marker_ids",
    "switch_changed",
    "previous_level",
    "morph_from_level",
    "morph_to_level",
    "morph_weight",
    "morph_max_line_error",
    "over_threshold_candidate_count",
    "over_threshold_levels",
]


def _quantiles(values: list[float]) -> dict[str, float]:
    array = np.asarray(values, dtype=np.float64)
    if array.size == 0:
        return {"min": 0.0, "p25": 0.0, "median": 0.0, "p75": 0.0, "max": 0.0, "mean": 0.0}
    return {
        "min": float(np.min(array)),
        "p25": float(np.percentile(array, 25)),
        "median": float(np.percentile(array, 50)),
        "p75": float(np.percentile(array, 75)),
        "max": float(np.max(array)),
        "mean": float(np.mean(array)),
    }


def compute_round_statistics(round_config: dict[str, Any], frames: list[dict[str, Any]]) -> dict[str, Any]:
    all_selected_errors: list[float] = []
    all_raw_errors: list[float] = []
    switch_events: list[dict[str, Any]] = []
    damage_forced_rows = 0
    selected_violations: list[dict[str, Any]] = []
    rejected_candidate_count = 0
    frame_stats: list[dict[str, Any]] = []

    for frame in frames:
        selected_errors: list[float] = []
        raw_errors: list[float] = []
        frame_switches: list[dict[str, Any]] = []
        frame_damage = 0
        frame_rejected = 0
        for layer in frame["layers"]:
            selected_errors.append(float(layer["selected_screen_error_px"]))
            raw_errors.append(float(layer["raw_selected_screen_error_px"]))
            all_selected_errors.append(float(layer["selected_screen_error_px"]))
            all_raw_errors.append(float(layer["raw_selected_screen_error_px"]))
            rejected_candidate_count += len(layer.get("over_threshold_candidate_levels", []))
            frame_rejected += len(layer.get("over_threshold_candidate_levels", []))
            if layer["damage_override"]["active"]:
                damage_forced_rows += 1
                frame_damage += 1
            if layer["selected_screen_error_px"] > float(round_config["threshold_px"]) + 1e-9:
                selected_violations.append(
                    {
                        "frame_index": frame["frame_index"],
                        "layer_id": layer["layer_id"],
                        "selected_level": layer["selected_level"],
                        "screen_error_px": layer["selected_screen_error_px"],
                        "threshold_px": round_config["threshold_px"],
                    }
                )
            switch = layer.get("switch") or {}
            if switch.get("changed"):
                event = {
                    "frame_index": frame["frame_index"],
                    "frame_name": frame["name"],
                    "layer_id": layer["layer_id"],
                    "layer_name": layer["layer_name"],
                    "previous_level": switch.get("previous_level"),
                    "current_level": switch.get("current_level"),
                    "morph": switch.get("morph"),
                }
                switch_events.append(event)
                frame_switches.append(event)

        frame_stats.append(
            {
                "frame_index": frame["frame_index"],
                "name": frame["name"],
                "selected_screen_error_distribution_px": _quantiles(selected_errors),
                "raw_selected_screen_error_distribution_px": _quantiles(raw_errors),
                "switch_count": len(frame_switches),
                "switch_events": frame_switches,
                "damage_forced_layer_count": frame_damage,
                "rejected_over_threshold_candidate_count": frame_rejected,
                "selected_threshold_violation_count": sum(
                    1
                    for layer in frame["layers"]
                    if layer["selected_screen_error_px"] > float(round_config["threshold_px"]) + 1e-9
                ),
            }
        )

    return {
        "round_id": round_config["round_id"],
        "label": round_config.get("label", round_config["round_id"]),
        "threshold_px": float(round_config["threshold_px"]),
        "frame_count": len(frames),
        "layer_count_per_frame": len(frames[0]["layers"]) if frames else 0,
        "selected_screen_error_distribution_px": _quantiles(all_selected_errors),
        "raw_selected_screen_error_distribution_px": _quantiles(all_raw_errors),
        "switch_count": len(switch_events),
        "switch_events": switch_events,
        "damage_forced_layer_frame_count": damage_forced_rows,
        "rejected_over_threshold_candidate_count": rejected_candidate_count,
        "selected_threshold_violations": selected_violations,
        "frames": frame_stats,
    }


def flatten_layer_row(round_config: dict[str, Any], frame: dict[str, Any], layer: dict[str, Any]) -> dict[str, Any]:
    switch = layer.get("switch") or {}
    morph = switch.get("morph") or {}
    damage = layer.get("damage_override") or {}
    over_levels = layer.get("over_threshold_candidate_levels", [])
    return {
        "round_id": round_config["round_id"],
        "round_label": round_config.get("label", round_config["round_id"]),
        "threshold_px": round_config["threshold_px"],
        "frame_index": frame["frame_index"],
        "frame_name": frame["name"],
        "layer_id": layer["layer_id"],
        "layer_name": layer["layer_name"],
        "raw_selected_level": layer["raw_selected_level"],
        "selected_level": layer["selected_level"],
        "selection_reason": layer["selection_reason"],
        "selected_screen_error_px": layer["selected_screen_error_px"],
        "raw_selected_screen_error_px": layer["raw_selected_screen_error_px"],
        "threshold_used_px": layer["threshold_px"],
        "view_depth_world": layer["view_depth_world"],
        "projection_scale_px_per_world": layer["projection_scale_px_per_world"],
        "damage_active": bool(damage.get("active", False)),
        "damage_marker_ids": ";".join(damage.get("marker_ids", [])),
        "switch_changed": bool(switch.get("changed", False)),
        "previous_level": switch.get("previous_level", ""),
        "morph_from_level": morph.get("from_level", ""),
        "morph_to_level": morph.get("to_level", ""),
        "morph_weight": morph.get("weight", ""),
        "morph_max_line_error": morph.get("max_line_interpolation_error", ""),
        "over_threshold_candidate_count": len(over_levels),
        "over_threshold_levels": ";".join(str(item["level"]) for item in over_levels),
    }


def records_to_csv(round_config: dict[str, Any], frames: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for frame in frames:
        for layer in frame["layers"]:
            writer.writerow(flatten_layer_row(round_config, frame, layer))
    return buffer.getvalue()


def render_round_markdown(round_config: dict[str, Any], frames: list[dict[str, Any]], stats: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# 层级选择报告 — {round_config.get('label', round_config['round_id'])}")
    lines.append("")
    lines.append(f"- 轮次 ID：`{round_config['round_id']}`")
    lines.append(f"- 屏幕误差阈值：`{float(round_config['threshold_px']):.2f} px`")
    lines.append(f"- 帧数：{stats['frame_count']}；每帧铺层数：{stats['layer_count_per_frame']}")
    lines.append(f"- 层级切换事件：{stats['switch_count']}")
    lines.append(f"- 损伤强制最高细节层-帧：{stats['damage_forced_layer_frame_count']}")
    lines.append(f"- 超阈值候选层级记录数：{stats['rejected_over_threshold_candidate_count']}")
    lines.append(f"- 最终所选层级超阈值情形：{len(stats['selected_threshold_violations'])}")
    dist = stats["selected_screen_error_distribution_px"]
    lines.append(
        f"- 所选层屏幕误差分布(px)：min={dist['min']:.4f}, p50={dist['median']:.4f}, "
        f"p75={dist['p75']:.4f}, max={dist['max']:.4f}"
    )
    lines.append("")
    lines.append("## 逐帧汇总")
    lines.append("")
    lines.append("| 帧 | 视角 | 阈值 | 各铺层有效层级与误差(px) | 切换 | 损伤强制 |")
    lines.append("|---:|---|---:|---|---:|---:|")
    for frame in frames:
        cells = []
        for layer in frame["layers"]:
            marker = "*" if layer["damage_override"]["active"] else ""
            cells.append(
                f"{layer['layer_name']}:L{layer['selected_level']}{marker}="
                f"{layer['selected_screen_error_px']:.3f}"
            )
        frame_stat = next(item for item in stats["frames"] if item["frame_index"] == frame["frame_index"])
        lines.append(
            f"| {frame['frame_index']:03d} | {frame['name']} | {float(round_config['threshold_px']):.2f} | "
            f"{'；'.join(cells)} | {frame_stat['switch_count']} | {frame_stat['damage_forced_layer_count']} |"
        )
    lines.append("")
    lines.append("`*` 表示该铺层被损伤标记区域强制为 L0。")
    lines.append("")
    lines.append("## 切换与混合事件")
    lines.append("")
    if stats["switch_events"]:
        lines.append("| 帧 | 铺层 | 旧层级 | 新层级 | 混合权重 | 最大连线误差 |")
        lines.append("|---:|---|---:|---:|---:|---:|")
        for event in stats["switch_events"]:
            morph = event["morph"] or {}
            lines.append(
                f"| {event['frame_index']:03d} | {event['layer_name']} | "
                f"L{event['previous_level']} | L{event['current_level']} | "
                f"{morph.get('weight', '')} | {morph.get('max_line_interpolation_error', ''):.2e} |"
            )
    else:
        lines.append("本相邻帧序列中没有有效层级切换。")
    lines.append("")
    lines.append("## 超阈值情形")
    lines.append("")
    lines.append("选择规则从粗到细取首个满足阈值的层级；L0 原始网格误差为 0，因此最终结果不会超阈值。")
    lines.append("下表列出被阈值拒绝的更粗候选层级，可用于判断阈值是否过严或过松。")
    lines.append("")
    lines.append("| 帧 | 铺层 | 被拒绝层级 | 屏幕误差(px) | 阈值(px) |")
    lines.append("|---:|---|---:|---:|---:|")
    any_rejected = False
    for frame in frames:
        for layer in frame["layers"]:
            for candidate in layer.get("over_threshold_candidate_levels", []):
                any_rejected = True
                lines.append(
                    f"| {frame['frame_index']:03d} | {layer['layer_name']} | L{candidate['level']} | "
                    f"{candidate['screen_error_px']:.4f} | {float(round_config['threshold_px']):.2f} |"
                )
    if not any_rejected:
        lines.append("| - | - | - | - | - |")
    lines.append("")
    return "\n".join(lines) + "\n"


def build_comparison(round_results: list[dict[str, Any]]) -> dict[str, Any]:
    keyed: dict[tuple[int, int], dict[str, dict[str, Any]]] = {}
    frame_names: dict[int, str] = {}
    layer_names: dict[int, str] = {}
    for result in round_results:
        round_config = result["round_config"]
        for frame in result["frames"]:
            frame_names[int(frame["frame_index"])] = frame["name"]
            for layer in frame["layers"]:
                key = (int(frame["frame_index"]), int(layer["layer_id"]))
                layer_names[int(layer["layer_id"])] = layer["layer_name"]
                keyed.setdefault(key, {})[round_config["round_id"]] = {
                    "round_id": round_config["round_id"],
                    "label": round_config.get("label", round_config["round_id"]),
                    "threshold_px": float(round_config["threshold_px"]),
                    "raw_selected_level": layer["raw_selected_level"],
                    "selected_level": layer["selected_level"],
                    "selected_screen_error_px": layer["selected_screen_error_px"],
                    "damage_active": layer["damage_override"]["active"],
                    "selection_reason": layer["selection_reason"],
                }

    rows: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    round_ids = [result["round_config"]["round_id"] for result in round_results]
    for (frame_index, layer_id), by_round in sorted(keyed.items()):
        selected_levels = [by_round[round_id]["selected_level"] for round_id in round_ids if round_id in by_round]
        row = {
            "frame_index": frame_index,
            "frame_name": frame_names[frame_index],
            "layer_id": layer_id,
            "layer_name": layer_names[layer_id],
            "rounds": by_round,
            "selected_levels": selected_levels,
            "differs_across_rounds": len(set(selected_levels)) > 1,
        }
        rows.append(row)
        if row["differs_across_rounds"]:
            differences.append(row)

    pair_counts: list[dict[str, Any]] = []
    for left, right in zip(round_ids[:-1], round_ids[1:]):
        count = 0
        for row in rows:
            if left in row["rounds"] and right in row["rounds"]:
                if row["rounds"][left]["selected_level"] != row["rounds"][right]["selected_level"]:
                    count += 1
        pair_counts.append({"left_round": left, "right_round": right, "different_frame_layer_count": count})

    return {
        "schema": "composite-lod-round-comparison/v1",
        "round_ids": round_ids,
        "frame_count": len(frame_names),
        "layer_count": len(layer_names),
        "total_frame_layer_rows": len(rows),
        "different_frame_layer_rows": len(differences),
        "pairwise_differences": pair_counts,
        "rows": rows,
        "differences": differences,
    }


def comparison_csv(comparison: dict[str, Any]) -> str:
    round_ids = comparison["round_ids"]
    columns = ["frame_index", "frame_name", "layer_id", "layer_name", "differs_across_rounds"]
    columns.extend(f"level_{round_id}" for round_id in round_ids)
    columns.extend(f"error_px_{round_id}" for round_id in round_ids)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in comparison["rows"]:
        item = {
            "frame_index": row["frame_index"],
            "frame_name": row["frame_name"],
            "layer_id": row["layer_id"],
            "layer_name": row["layer_name"],
            "differs_across_rounds": row["differs_across_rounds"],
        }
        for round_id in round_ids:
            round_row = row["rounds"].get(round_id)
            item[f"level_{round_id}"] = round_row["selected_level"] if round_row else ""
            item[f"error_px_{round_id}"] = (
                f"{round_row['selected_screen_error_px']:.6f}" if round_row else ""
            )
        writer.writerow(item)
    return buffer.getvalue()


def comparison_markdown(comparison: dict[str, Any]) -> str:
    lines = ["# 多轮阈值层级选择对比", ""]
    lines.append(f"- 轮次：{', '.join(comparison['round_ids'])}")
    lines.append(f"- 帧-铺层组合：{comparison['total_frame_layer_rows']}")
    lines.append(f"- 不同轮次选择不同的组合：{comparison['different_frame_layer_rows']}")
    for pair in comparison["pairwise_differences"]:
        lines.append(
            f"- `{pair['left_round']}` vs `{pair['right_round']}`："
            f"{pair['different_frame_layer_count']} 个帧-铺层选择不同"
        )
    lines.append("")
    header = "| 帧 | 铺层 | " + " | ".join(comparison["round_ids"]) + " | 差异 |"
    separator = "|---:|---|" + "---:|" * len(comparison["round_ids"]) + "---|"
    lines.extend([header, separator])
    for row in comparison["rows"]:
        cells = []
        for round_id in comparison["round_ids"]:
            round_row = row["rounds"].get(round_id)
            cells.append(f"L{round_row['selected_level']}" if round_row else "-")
        lines.append(
            f"| {row['frame_index']:03d} | {row['layer_name']} | "
            + " | ".join(cells)
            + f" | {'是' if row['differs_across_rounds'] else '否'} |"
        )
    lines.append("")
    return "\n".join(lines)
