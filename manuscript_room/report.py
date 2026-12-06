from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .engine import SessionRun, truth_check
from .models import LoadedDataset


def preference_switch_analysis(run: SessionRun) -> dict[str, Any]:
    if not run.crossover_events:
        return {
            "available": False,
            "passed": False,
            "statement": "未检测到主导主题切换。",
        }
    chosen = None
    for item in run.crossover_events:
        if item["to_topic"] in run.dominant_topics:
            chosen = item
            break
    if chosen is None:
        chosen = run.crossover_events[-1]
    old_topic = chosen["from_topic"]
    new_topic = chosen["to_topic"]
    old_peak = float(run.trajectory[0]["topic_scores"].get(old_topic, 0.0))
    for step in run.trajectory[: chosen["event_index"]]:
        old_peak = max(
            old_peak, float(step["topic_scores"].get(old_topic, 0.0))
        )
    old_final = float(run.topic_scores.get(old_topic, 0.0))
    new_final = float(run.topic_scores.get(new_topic, 0.0))
    passed = (
        old_final < old_peak
        and new_final > old_final
        and new_topic in run.dominant_topics
    )
    return {
        "available": True,
        "passed": passed,
        "from_topic": old_topic,
        "to_topic": new_topic,
        "crossover_event_id": chosen["event_id"],
        "crossover_timestamp": chosen["timestamp"],
        "old_topic_peak_raw_score": old_peak,
        "old_topic_final_raw_score": old_final,
        "new_topic_final_raw_score": new_final,
        "old_topic_score_decreased": old_final < old_peak,
        "new_topic_overtook_old": new_final > old_final,
        "statement": (
            "新主题得分超过经指数衰减的旧主题，完成偏好切换。"
            if passed
            else "偏好切换样本未满足衰减超车条件。"
        ),
    }


def serialize_run(
    dataset: LoadedDataset,
    run: SessionRun,
    *,
    include_trajectory: bool = True,
) -> dict[str, Any]:
    final_topics = sorted(
        dataset.canonical_topics,
        key=lambda topic: (
            -run.distribution.get(topic, 0.0),
            topic,
        ),
    )
    return {
        "session_id": run.session_id,
        "session_config": {
            "initial_weights": dict(run.config.initial_weights),
            "half_life_seconds": run.config.half_life_seconds,
            "topic_half_lives": dict(run.config.topic_half_lives),
            "started_at": run.config.started_at_text,
            "compare_to_session_id": run.config.compare_to_session_id,
            "batch_index": run.config.batch_index,
        },
        "event_count": len(run.events),
        "final_time": run.final_time,
        "decay_trajectory": run.trajectory if include_trajectory else [],
        "final_topic_scores": dict(run.topic_scores),
        "final_interest_distribution": dict(run.distribution),
        "final_topics_ranked": [
            {
                "topic": topic,
                "raw_score": float(run.topic_scores.get(topic, 0.0)),
                "normalized_interest": float(
                    run.distribution.get(topic, 0.0)
                ),
            }
            for topic in final_topics
        ],
        "dominant_topic": run.dominant_topic,
        "dominant_topics": list(run.dominant_topics),
        "runner_up_topic": run.runner_up_topic,
        "is_tie": run.is_tie,
        "tie_threshold": dataset.config.tie_threshold,
        "no_interest": run.no_interest,
        "supporting_events": list(run.supporting_events),
        "crossover_events": list(run.crossover_events),
        "preference_switch": preference_switch_analysis(run),
        "recommendations": list(run.recommendations),
        "truth_check": truth_check(run, run.config.truth, dataset),
    }


def _fmt(value: float) -> str:
    return f"{value:.6f}"


def _fmt_signed(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.6f}"


def render_human_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("手稿整理室确定性兴趣与排序报告")
    lines.append("=" * 34)
    load = report["loading"]
    lines.append(
        f"有效版本 {load['accepted_version_count']} / 事件 {load['accepted_event_count']}；"
        f"装载错误 {load['error_count']} 条。"
    )
    if load["errors"]:
        lines.append("装载错误清单：")
        for error in load["errors"]:
            lines.append(
                f"  - [{error['code']}] {error['field_path']} "
                f"(版本={error['version_id']}): {error['message']}"
            )
    alias_preview = ", ".join(
        f"{alias}->{canonical}"
        for alias, canonical in load["topic_alias_table"].items()
        if alias != canonical
    )
    lines.append(f"别名主题归并：{alias_preview}")
    lines.append("")

    for session in report["sessions"]:
        lines.append(
            f"[会话 {session['session_id']}] 主导主题："
            + ("并列 " if session["is_tie"] else "")
            + ("、".join(session["dominant_topics"]) or "无")
        )
        top_topics = session["final_topics_ranked"][:3]
        lines.append(
            "  兴趣分布："
            + ", ".join(
                f"{item['topic']}={_fmt(item['normalized_interest'])}"
                for item in top_topics
            )
        )
        switch = session["preference_switch"]
        if switch.get("available"):
            lines.append(
                f"  超车：{switch['from_topic']} -> {switch['to_topic']} "
                f"于 {switch['crossover_timestamp']}；"
                f"旧主题 {_fmt(switch['old_topic_final_raw_score'])}，"
                f"新主题 {_fmt(switch['new_topic_final_raw_score'])}，"
                f"衰减验证={'通过' if switch['passed'] else '未通过'}"
            )
        lines.append("  下一批整理顺序（全体版本名次）：")
        for item in session["recommendations"][: report["top_n"]]:
            basis = item["rank_basis"]
            lines.append(
                f"    {item['rank']}. {item['version_id']} "
                f"总分={_fmt(item['recommendation_score'])} "
                f"(兴趣={_fmt(item['interest_contribution'])}, "
                f"相似={_fmt(item['similarity_contribution'])}); "
                f"依据={basis['primary_driver']}；{basis['explanation']}"
            )
        lines.append(
            f"  真值核对：{'通过' if session['truth_check']['passed'] else '未通过'}"
        )
        lines.append("")

    incremental = report.get("incremental")
    if incremental:
        dependency = incremental["dependency"]
        comparison = incremental["full_recompute_comparison"]
        lines.append("[区间回溯与全量复核]")
        lines.append(
            f"  区间 {dependency['interval_id']}；"
            f"重算得分 {dependency['recomputed_score_count']} 项，"
            f"名次区间 {dependency['rank_interval']}，"
            f"区间外保持 {dependency['unaffected_verification']['checked_count']} 个版本。"
        )
        first = comparison["first_difference"]
        if first is None:
            lines.append(
                f"  全量数值比对一致；比较维度 {comparison['dimensions_compared']}，"
                f"最大绝对差 {comparison['max_abs_difference']:.3e}。"
            )
        else:
            lines.append(
                f"  首个差异：版本={first['version_id']} 主题={first['topic']} "
                f"字段={first['field']} 回溯={first['incremental_score']} "
                f"全量={first['full_score']}。"
            )
        lines.append("")

    database = report.get("database")
    if database:
        lines.append("[SQLite 快照]")
        for save in database["saves"]:
            lines.append(
                f"  {save['session_id']} v{save['trajectory_version']} "
                f"{save['status']}"
            )
        old = database.get("old_version_lookup")
        current = database.get("current_lookup")
        lines.append(
            f"  旧版本可回查={old['found'] if old else False}；"
            f"当前版本={current['trajectory_version'] if current else None}；"
            f"快照总数={database['stats']['snapshot_count']}。"
        )
        lines.append("")

    for batch in report.get("batch_advice", []):
        lines.append(f"[批次建议 {batch['session_id']}]")
        lines.append(
            f"  前列变化：{batch['top_order_before']} -> {batch['top_order_after']}；"
            f"主导因素={batch['cross_batch_dominant_factor']}。"
        )
        for category in ("decay_drop", "new_topic_rise", "similarity_change"):
            items = batch[category]
            if not items:
                continue
            lines.append(f"  {category}：")
            for item in items:
                retained = "、".join(
                    topic["topic"] for topic in item["retained_topics"]
                ) or "无"
                lines.append(
                    f"    {item['version_id']} 名次 "
                    f"{item['previous_rank']}->{item['current_rank']} "
                    f"({item['rank_position_change']:+d})；"
                    f"得分 {_fmt(item['score_before'])}->{_fmt(item['score_after'])}；"
                    f"保留主题 {retained}。"
                )
        lines.append(f"  建议：{batch['editorial_recommendation']}")
        lines.append("")

    acceptance = report["acceptance"]
    lines.append("[验收]")
    for check in acceptance["checks"]:
        lines.append(
            f"  - {check['name']}: {'通过' if check['passed'] else '未通过'}"
        )
    lines.append(
        f"  总结果：{'全部通过' if acceptance['passed'] else '存在未通过项'}"
    )
    return "\n".join(lines)


def write_json_report(report: dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
        sort_keys=False,
        allow_nan=False,
    )
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(serialized + "\n", encoding="utf-8")
    temporary.replace(path)
    return path
