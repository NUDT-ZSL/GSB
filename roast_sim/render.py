"""Human-readable diagnostics rendering."""

from __future__ import annotations

from typing import Any


def _fmt(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def _failed_condition_text(item: dict[str, Any]) -> str:
    observation = item.get("observation", {})
    condition = item.get("condition", {})
    if condition.get("type") == "state":
        return (
            f"{observation.get('state_key')}={_fmt(observation.get('actual'))} "
            f"不满足 {observation.get('operator')} {_fmt(observation.get('expected'))}"
        )
    if condition.get("type") == "mark":
        return (
            f"标记 {observation.get('mark')} 实际 {observation.get('actual_count')} "
            f"少于 {observation.get('required_count')}"
        )
    if condition.get("type") == "card_applied":
        return f"卡牌 {observation.get('card_id')} 尚未生效"
    if condition.get("type") == "round":
        return (
            f"轮次 {observation.get('actual_round')} "
            f"不满足 {observation.get('operator')} {observation.get('expected')}"
        )
    return "前置条件不成立"


def render_diagnostics(simulation: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("咖啡烘焙逐轮诊断")
    lines.append(
        f"轮次 {simulation['diagnostics']['round_count']}，"
        f"生效卡牌 {simulation['diagnostics']['effective_card_count']} 张，"
        f"新增顺延 {simulation['diagnostics']['new_deferral_count']} 张"
    )
    for round_record in simulation["rounds"]:
        lines.append("")
        lines.append(
            f"第 {round_record['round']} 轮  触发来源: "
            f"{', '.join(round_record['recipe_triggers']) or '(无)'}"
        )
        before = round_record["state_before"]
        after = round_record["state_after"]
        lines.append(
            f"  状态: 温度 {_fmt(before['temperature'])} -> "
            f"{_fmt(after['temperature'])}；明度 "
            f"{_fmt(before['bean_lightness'])} -> "
            f"{_fmt(after['bean_lightness'])}"
        )
        if not round_record["effective_cards"]:
            lines.append("  生效卡牌: (无)")
        for card in round_record["effective_cards"]:
            basis = card["selection_basis"]
            effect_text = "；".join(
                f"{item['target']} {_fmt(item['before'])} -> "
                f"{_fmt(item['after'])}"
                f"{' [截断]' if item['clipped'] else ''}"
                for item in card["effects"]
            )
            deferred_text = (
                f" [顺延后生效，原轮 {card['deferral_resolution']['origin_round']}]"
                if card["was_deferred"]
                else ""
            )
            consumed_text = ""
            if card["response_trigger_consumed"]:
                consumed_text = (
                    f" [消费响应 {card['response_trigger_consumed']['token_id']}]"
                )
            lines.append(
                f"  #{card['sequence']} {card['card_id']} "
                f"priority={basis['priority_value']} "
                f"import_order={basis['import_order_value']} "
                f"channel={card['effect_channel']}"
                f"{deferred_text}{consumed_text}"
            )
            if effect_text:
                lines.append(f"      效果: {effect_text}")
        for conflict in round_record["write_conflicts"]:
            if not conflict["multiple_cards"]:
                continue
            series = " | ".join(
                f"{item['card_id']}={_fmt(item['intermediate_after'])}"
                for item in conflict["intermediate_values"]
            )
            lines.append(
                f"  写冲突 {conflict['target']}: {series}"
            )
        for deferred in round_record["deferred_cards"]:
            reason = deferred["reason"]
            cause = deferred["cause_card_id"]
            lines.append(
                f"  顺延 {deferred['card_id']} -> 第 "
                f"{round_record['round'] + 1} 轮；原因: {reason}"
                + (f"，由 {cause} 触发" if cause else "")
            )
            for failed in deferred["failed_conditions"]:
                lines.append(
                    f"      {failed['field_path']}: "
                    f"{_failed_condition_text(failed)}"
                )
        for revalidation in round_record["deferred_revalidations"]:
            if revalidation["phase"] == "round_end":
                continue
            detail = (
                f"，在 {revalidation.get('after_card_id')} 后"
                if revalidation.get("after_card_id")
                else ""
            )
            lines.append(
                f"  重校验 {revalidation['card_id']} "
                f"{revalidation['phase']}={revalidation['result']}{detail}"
            )
        for mutex in round_record["response_mutex"]:
            blocked = ", ".join(
                token["token_id"] for token in mutex["blocked_tokens"]
            )
            lines.append(
                f"  主动/响应互斥 {mutex['source']}: 主动 "
                f"{', '.join(mutex['active_cards'])} 优先，阻断响应令牌 {blocked}"
            )
        emitted = round_record["response"]["emitted"]
        consumed = round_record["response"]["consumed"]
        if emitted or consumed:
            lines.append(
                f"  响应令牌: 发出 {len(emitted)}，消费 {len(consumed)}，"
                f"轮末未消费 {len(round_record['response']['unconsumed_after_round'])}"
            )
    lines.append("")
    lines.append("阶段证据链")
    stage_assessment = simulation["stage_assessment"]
    for stage in stage_assessment["stages"]:
        if stage["achieved"]:
            lines.append(
                f"  {stage['stage_id']}: 达成于第 "
                f"{stage['first_achieved_round']} 轮"
                + (
                    f"（{stage['first_achieved_after_card_id']} 生效后）"
                    if stage["first_achieved_after_card_id"]
                    else ""
                )
                + f"；结论 {stage['conclusion']}"
            )
        else:
            lines.append(f"  {stage['stage_id']}: 未达成")
        for condition in stage["conditions"]:
            satisfied_round = condition["first_satisfied_round"]
            card_suffix = (
                f" / {condition['first_satisfied_after_card_id']}"
                if condition["first_satisfied_after_card_id"]
                else ""
            )
            lines.append(
                f"      {condition['field_path']}: "
                f"首次满足轮 {satisfied_round}{card_suffix}，"
                f"轮末仍满足={condition['satisfied_at_final']}"
            )
    lines.append(
        f"  最终阶段: {stage_assessment['final_stage']}；"
        f"最终状态: {simulation['final_state']}"
    )
    if simulation["unconsumed_response_triggers"]:
        lines.append("")
        lines.append("未消费响应触发")
        for token in simulation["unconsumed_response_triggers"]:
            lines.append(
                f"  {token['token_id']} source={token['source']} "
                f"origin={token['origin_card_id']}@R{token['origin_round']} "
                f"status={token['status']}"
            )
    if simulation["unresolved_deferred_cards"]:
        lines.append("")
        lines.append("未解决顺延卡牌")
        for deferred in simulation["unresolved_deferred_cards"]:
            lines.append(
                f"  {deferred['card_id']} origin=R{deferred['origin_round']} "
                f"reason={deferred['reason_code']}"
            )
    return "\n".join(lines)


def render_replay(result: dict[str, Any]) -> str:
    replay = result["local_replay"]
    lines = [
        f"局部重推起点: 第 {result['affected_round']} 轮",
        f"逐轮比对: {replay['compared_rounds']} 轮",
        f"差异数: {replay['diff_count']}",
        f"阶段结论一致: {replay['stage_conclusion_match']}",
    ]
    for difference in replay["differences"]:
        if difference["kind"] == "round":
            lines.append(f"  第 {difference['round']} 轮:")
            for item in difference["differences"]:
                lines.append(
                    f"    {item.get('label', item['field'])}: "
                    f"local={item['local']} full={item['full']}"
                )
        else:
            lines.append("  阶段结论差异:")
            for item in difference["differences"]:
                lines.append(
                    f"    local={item['local']} full={item['full']}"
                )
    return "\n".join(lines)
