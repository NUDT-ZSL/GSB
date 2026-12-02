from __future__ import annotations

import json
from typing import Any


def _short_fingerprint(value: str) -> str:
    return value[:16] + "..." if len(value) > 16 else value


def _source_line(item: dict[str, Any]) -> str:
    source = item["source"]
    return (
        f"{item['member_id']:>4} {item['action_id']:<20} "
        f"av={item['action_value']:>4} "
        f"rel={source['queue_action_value']:>4} "
        f"decl={source['declared_at']:>3}+prep{source['prep_duration']:>3}"
        f"+aim{source['aim_duration']:>3}+def{source['deficit_action_value']:>4}"
        f" | init{source['initial_action_value']:>3}+rec{source['recovery_amount']:>3}"
        f"=>{source['available_before_overflow']:>4}"
        f"/fold{source['folded_available_action_value']:>3} "
        f"| {'可打断' if item['interruptible'] else '不可打断'}"
    )


def render_replay_report(result: dict[str, Any], title: str = "射箭训练复盘") -> str:
    summary = result["summary"]
    lines: list[str] = []
    add = lines.append
    add(f"# {title}")
    add(
        f"版本: {result['version']}  种子: {result['seed']}  "
        f"参数指纹: {_short_fingerprint(result['fingerprint'])}"
    )
    if result.get("local_recompute"):
        local_meta = result["local_recompute"]
        add(
            "局部重算: cutoff="
            f"{local_meta['cutoff_time']}  "
            f"受影响队员={','.join(local_meta['affected_member_ids']) or '-'}"
        )
    add(
        f"汇总: 出手={summary['fire_count']} 取消={summary['cancel_count']} "
        f"并列={summary['tie_count']} 溢出记录={summary['overflow_record_count']} "
        f"队列差异={summary['queue_diff_count']}"
    )
    add("")

    add("## 参数装载错误")
    if not result["issues"]:
        add("无（E_PARAM 0 条）")
    else:
        for issue in result["issues"]:
            add(
                f"{issue['code']} {issue['source']}:{issue['row']} "
                f"{issue['message']}"
            )
    add("")

    add("## 初始行动队列与行动值来源")
    add("队列键: 行动值, 声明时刻, 抢射优先级, 队员优先级, 动作编号, 出手序号")
    for item in result["initial_queue"]:
        add(_source_line(item))
        if item["overflow_id"]:
            add(
                f"     ^ {item['overflow_id']} 触发溢出折算；"
                f"队列键={item['queue_key']}"
            )
    add("")

    add("## 行动值溢出折算")
    if not result["overflow_records"]:
        add("无")
    for item in result["overflow_records"]:
        add(
            f"{item['basis_id']} 队员={item['member_id']} 动作={item['action_id']} "
            f"折算前={item['before_action_value']} 折算后={item['after_action_value']} "
            f"阈值={item['overflow_threshold']} 额外出手权={item['extra_shot_rights']} "
            f"折算次数={item['fold_count']}"
        )
        add(f"     公式: {item['formula']}")
        for step in item["steps"]:
            add(
                f"     第{step['fold_index']}次: "
                f"{step['before']} - {step['threshold']} = {step['after']}"
            )
    add("")

    add("## 并列抢射裁决")
    if not result["tie_decisions"]:
        add("无")
    for item in result["tie_decisions"]:
        winner = item["winner"]
        add(
            f"{item['basis_id']} t={item['time']} "
            f"胜者={winner['member_id']}/{winner['action_id']} "
            f"依据={item['basis']} 抢射事件={','.join(item['rush_event_ids']) or '-'}"
        )
        for loser in item["losers"]:
            add(
                f"     并列落败={loser['member_id']}/{loser['action_id']} "
                f"保留行动值={loser['action_value']} "
                f"进入下一比较"
            )
    add("")

    add("## 实际出手顺序")
    add(
        "轮次 时刻 队员 动作                     行动值 锁定时刻 类型           "
        "出手序号 依据"
    )
    for item in result["firing_events"]:
        basis = item["basis_id"]
        if item["tie_basis_id"]:
            basis += "+" + item["tie_basis_id"]
        add(
            f"{item['round']:>4} {item['time']:>4} {item['member_id']:>4} "
            f"{item['action_id']:<24} {item['action_value']:>6} "
            f"{str(item['locked_at']):>8} {item['shot_kind']:<14} "
            f"{item['shot_ordinal']:>8} {basis}"
        )
    add("")

    add("## 教练叫停裁决与重排前后队列差异")
    if not result["interrupt_decisions"]:
        add("无")
    for item in result["interrupt_decisions"]:
        add(
            f"{item['basis_id']} t={item['time']} 事件={item['event_id']} "
            f"队员={item['member_id']} 动作={item['action_id']} "
            f"状态={item['state_before']} 结果={item['outcome']} "
            f"行动值={item['action_value']} 剩余={item['remaining_action_value']}"
        )
        add(f"     依据: {item['reason']}")
    add("取消动作清单:")
    if not result["cancellations"]:
        add("  无")
    for item in result["cancellations"]:
        add(
            f"  t={item['time']} {item['basis_id']} "
            f"{item['member_id']}/{item['action_id']} "
            f"打断前={item['state_before']} 剩余行动值={item['remaining_action_value']}"
        )
    for item in result["queue_diffs"]:
        add(
            f"{item['queue_id']} t={item['time']} 事件={item['event_id']} "
            f"移除={','.join(item['removed']) or '-'} "
            f"其余重排={'是' if item['reordered'] else '否'} "
            "（保留原行动值）"
        )
        add("     重排前: " + " | ".join(
            f"{entry['member_id']}/{entry['action_id']}@{entry['action_value']}"
            for entry in item["before"]
        ))
        add("     重排后: " + " | ".join(
            f"{entry['member_id']}/{entry['action_id']}@{entry['action_value']}"
            for entry in item["after"]
        ))
    add("")

    add("## 复盘诊断时间轴")
    add(
        "时刻 轮次 队员 动作                     当前行动值 剩余 状态 依据 备注"
    )
    for item in result["diagnostics"]:
        add(
            f"{item['time']:>4} {item['round']:>4} {item['member_id']:>4} "
            f"{item['action_id']:<24} {item['current_action_value']:>10} "
            f"{item['remaining_action_value']:>4} {item['state']:<4} "
            f"{item['basis_id']:<9} {item['note']}"
        )
    add("")

    add("## 队员统计汇总")
    add(
        "队员 出手次数 取消次数 并列落败次数 溢出额外出手权 被打断平均行动值"
    )
    for member_id in sorted(result["member_stats"]):
        item = result["member_stats"][member_id]
        add(
            f"{member_id:>4} {item['fire_count']:>8} {item['cancel_count']:>8} "
            f"{item['tie_loss_count']:>12} {item['overflow_count']:>14} "
            f"{item['average_interrupted_action_value']:>20.2f}"
        )
    return "\n".join(lines) + "\n"


def render_local_comparison(
    local: dict[str, Any],
    comparison: dict[str, Any],
) -> str:
    meta = local["local_recompute"]
    lines: list[str] = []
    add = lines.append
    add("# 参数修订局部重算与全量重算核对")
    add(
        f"版本: {meta.get('base_version', '?')} -> "
        f"{meta.get('target_version', '?')}"
    )
    add(f"受影响队员: {','.join(meta['affected_member_ids']) or '-'}")
    cutoffs = meta.get("affected_member_cutoffs", {})
    add(
        "各队员首个改动声明时刻: "
        + (
            ", ".join(
                f"{member_id}={cutoffs[member_id]}"
                for member_id in sorted(cutoffs)
            )
            or "-"
        )
    )
    add(f"首个改动声明时刻(cutoff): {meta['cutoff_time']}")
    add(f"全局参数变化: {'是' if meta['global_parameter_changed'] else '否'}")
    add(f"受影响动作: {','.join(meta['affected_action_ids']) or '-'}")
    add(f"重算动作集合: {','.join(meta['recomputed_action_ids']) or '-'}")
    add(
        "复用基线前缀: "
        f"出手{meta['reused_prefix']['firing_events']} "
        f"诊断{meta['reused_prefix']['diagnostics']} "
        f"打断{meta['reused_prefix']['interrupt_decisions']}"
    )
    suffix = meta.get("independent_suffix_run", {})
    add(
        "独立后缀重放: "
        f"动作{suffix.get('action_count', 0)} "
        f"事件{suffix.get('event_count', 0)} "
        f"出手{suffix.get('fire_count', 0)} "
        f"取消{suffix.get('cancel_count', 0)}"
    )
    add(f"策略: {meta['strategy']}")
    add("")
    add(f"逐单元逐时刻比对结果: {comparison['status']}")
    add(f"核对单元数: {comparison['checked_unit_count']}")
    add(f"核对观察记录数: {comparison['checked_observation_count']}")
    add(
        "比对归一化: 单元编号、时刻、状态、行动值、锁定时刻与裁决理由；"
        "局部重放产生的内部序号不参与数值相等判断"
    )
    add(
        "不一致单元编号: "
        + (",".join(comparison["inconsistent_unit_ids"]) or "无")
    )
    add(
        "首个不一致时刻: "
        + (
            str(comparison["first_inconsistent_time"])
            if comparison["first_inconsistent_time"] is not None
            else "无"
        )
    )
    if comparison["mismatches"]:
        add("")
        add("不一致明细:")
        for item in comparison["mismatches"]:
            add(
                f"  {item['action_id']}#{item['shot_ordinal']} "
                f"local={item['local_observation_count']} "
                f"full={item['full_observation_count']}"
            )
    return "\n".join(lines) + "\n"


def render_version_diff(diff: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    add("# SQLite 参数版本差异摘要")
    add(
        f"{diff['old_version']} -> {diff['new_version']}: "
        f"出手数 {diff['old_fire_count']} -> {diff['new_fire_count']}, "
        f"变化轮次 {diff['changed_round_count']}"
    )
    if not diff["changed_rounds"]:
        add("出手次序无变化")
    for item in diff["changed_rounds"]:
        add(f"轮次 {item['round']}:")
        add("  旧: " + (" | ".join(
            f"{entry['member_id']}/{entry['action_id']}"
            f"[{entry['shot_kind']}#{entry['shot_ordinal']}]@t{entry['time']}"
            for entry in item["old"]
        ) or "-"))
        add("  新: " + (" | ".join(
            f"{entry['member_id']}/{entry['action_id']}"
            f"[{entry['shot_kind']}#{entry['shot_ordinal']}]@t{entry['time']}"
            for entry in item["new"]
        ) or "-"))
    add(
        "取消动作新增: "
        + (",".join(str(item) for item in diff["cancellation_added"]) or "无")
    )
    add(
        "取消动作移除: "
        + (",".join(str(item) for item in diff["cancellation_removed"]) or "无")
    )
    return "\n".join(lines) + "\n"


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
