"""Three-way evidence judgment for extracted statements."""

from __future__ import annotations

from typing import Any

from .models import (
    CHANNEL_LABELS,
    DIRECTION_LABELS,
    MAGNITUDE_LABELS,
    ChannelEvidence,
    Statement,
)


_OPPOSITE = {"up": "down", "down": "up"}


def _observed_summary(evidence: ChannelEvidence) -> str:
    if not evidence.comparable:
        return "读数不可比较"
    return (
        f"基线均值 {evidence.baseline_mean} {evidence.unit}，"
        f"末端均值 {evidence.endpoint_mean} {evidence.unit}，"
        f"区间 {evidence.interval_min}~{evidence.interval_max} {evidence.unit}，"
        f"方向{DIRECTION_LABELS.get(evidence.direction or 'unknown', '未知')}"
    )


def _conflict_explanation(
    statement: Statement,
    evidence: ChannelEvidence,
    conflict_type: str,
) -> str:
    channel = CHANNEL_LABELS.get(statement.channel, statement.channel)
    observed_direction = DIRECTION_LABELS.get(evidence.direction or "unknown", "未知")
    claim_direction = DIRECTION_LABELS.get(statement.direction, "未知")
    if conflict_type == "opposite_direction":
        return (
            f"日志称{channel}{claim_direction}，但时窗读数由 "
            f"{evidence.baseline_mean} {evidence.unit} 变为 "
            f"{evidence.endpoint_mean} {evidence.unit}，实际方向为{observed_direction}"
        )
    if conflict_type == "magnitude_shortfall":
        return (
            f"日志称{channel}{MAGNITUDE_LABELS.get(statement.magnitude, '')}"
            f"{claim_direction}，但读数变化仅"
            f"{MAGNITUDE_LABELS.get(evidence.magnitude or 'none', '未达到')}"
            "，量级不足"
        )
    if conflict_type == "stable_but_changed":
        return (
            f"日志称{channel}稳定/无明显变化，但读数由 "
            f"{evidence.baseline_mean} {evidence.unit} 变为 "
            f"{evidence.endpoint_mean} {evidence.unit}，"
            f"呈现{MAGNITUDE_LABELS.get(evidence.magnitude or 'none', '')}"
            f"{observed_direction}变化"
        )
    if conflict_type == "negated_but_observed":
        return (
            f"日志否定{channel}{claim_direction}，但读数实际出现"
            f"{MAGNITUDE_LABELS.get(evidence.magnitude or 'none', '')}"
            f"{observed_direction}（{evidence.baseline_mean}→"
            f"{evidence.endpoint_mean} {evidence.unit}）"
        )
    return (
        f"日志结论与{channel}读数不一致："
        f"{_observed_summary(evidence)}"
    )


def judge_claim(
    statement: Statement,
    evidence: ChannelEvidence,
) -> dict[str, Any]:
    """Return support/conflict/neutral plus an optional evidence conflict."""
    base: dict[str, Any] = {
        "channel": statement.channel,
        "statement": statement.to_dict(),
        "evidence": evidence.to_dict(),
        "status": "neutral",
        "reason": "",
        "conflict": None,
    }

    if statement.speculative:
        base["reason"] = "句子含推测语气，缺少可直接核验的断言"
        return base
    if statement.needs_history:
        base["reason"] = "结论依赖历史同期数据，当前时窗无法独立判定"
        return base
    if statement.direction == "unknown":
        base["reason"] = "未抽取到明确的变化方向"
        return base
    if not evidence.comparable:
        base["reason"] = evidence.reason or "时窗读数不完整，标记为不可比较"
        return base

    ev_direction = evidence.direction or "unknown"
    claim_direction = statement.direction
    conflict_type: str | None = None

    if statement.negated and claim_direction in {"up", "down"}:
        if ev_direction == claim_direction:
            tolerance = (
                statement.magnitude == "strong"
                or statement.trigger in {"异常波动", "异常", "显著异常"}
            )
            if tolerance and evidence.magnitude in {"none", "mild"}:
                base["status"] = "supported"
                base["reason"] = "读数仅有轻微或未达明显阈值的变化，与否定明显变化相容"
            elif tolerance:
                conflict_type = "negated_but_observed"
            else:
                conflict_type = "negated_but_observed"
        else:
            base["status"] = "supported"
            base["reason"] = (
                f"读数为{DIRECTION_LABELS.get(ev_direction, '未知')}，"
                f"与“未出现{claim_direction}”的否定结论一致"
            )
        return _finalize_claim(base, statement, evidence, conflict_type)

    if claim_direction == "steady":
        if ev_direction == "steady":
            base["status"] = "supported"
            base["reason"] = "时窗首末均值变化低于通道方向阈值"
        elif evidence.magnitude == "strong":
            if statement.negated:
                conflict_type = "negated_but_observed"
            else:
                conflict_type = "stable_but_changed"
        else:
            base["reason"] = (
                "读数存在小幅变化，但不足以判定日志稳定结论为矛盾"
            )
        return _finalize_claim(base, statement, evidence, conflict_type)

    # Non-negated directional claim.
    if ev_direction in _OPPOSITE and claim_direction == _OPPOSITE[ev_direction]:
        conflict_type = "opposite_direction"
    elif ev_direction == "steady":
        if statement.magnitude == "strong":
            conflict_type = "stable_but_changed"
        else:
            base["reason"] = "读数保持稳定，小幅方向断言证据不足"
    elif ev_direction == claim_direction:
        if statement.magnitude == "strong" and evidence.magnitude in {"none", "mild"}:
            conflict_type = "magnitude_shortfall"
        elif statement.sustained and evidence.sustained is False:
            base["reason"] = "方向一致，但读数未形成持续同向变化，证据不足"
        else:
            base["status"] = "supported"
            base["reason"] = (
                f"读数方向为{DIRECTION_LABELS.get(ev_direction, '未知')}，"
                f"量级为{MAGNITUDE_LABELS.get(evidence.magnitude or 'none', '未说明')}"
            )
    return _finalize_claim(base, statement, evidence, conflict_type)


def _finalize_claim(
    base: dict[str, Any],
    statement: Statement,
    evidence: ChannelEvidence,
    conflict_type: str | None,
) -> dict[str, Any]:
    if conflict_type is None:
        if base["status"] != "supported":
            base["status"] = "neutral"
        return base

    base["status"] = "conflict"
    base["reason"] = _conflict_explanation(statement, evidence, conflict_type)
    base["conflict"] = {
        "sentence_fragment": {
            "text": statement.snippet,
            "span_start": statement.span_start,
            "span_end": statement.span_end,
        },
        "channel": statement.channel,
        "channel_label": CHANNEL_LABELS.get(statement.channel, statement.channel),
        "claim_direction": statement.direction,
        "observed_direction": evidence.direction,
        "baseline_mean": evidence.baseline_mean,
        "baseline_min": evidence.baseline_min,
        "baseline_max": evidence.baseline_max,
        "endpoint_mean": evidence.endpoint_mean,
        "endpoint_min": evidence.endpoint_min,
        "endpoint_max": evidence.endpoint_max,
        "interval_min": evidence.interval_min,
        "interval_max": evidence.interval_max,
        "unit": evidence.unit,
        "conflict_type": conflict_type,
        "explanation": base["reason"],
    }
    return base


def judge_sentence(
    statements: list[Statement],
    evidence_by_channel: dict[str, ChannelEvidence],
) -> dict[str, Any]:
    """Aggregate claim judgments into one of entailment/neutral/contradiction."""
    claims: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for statement in statements:
        evidence = evidence_by_channel[statement.channel]
        decision = judge_claim(statement, evidence)
        claims.append(decision)
        if decision["conflict"] is not None:
            conflicts.append(decision["conflict"])

    total = len(statements)
    supported = sum(1 for claim in claims if claim["status"] == "supported")
    conflict_count = len(conflicts)
    comparable = sum(
        1 for claim in claims if claim["evidence"].get("comparable") is True
    )
    known_direction = sum(
        1
        for claim in claims
        if claim["statement"].get("direction") in {"up", "down", "steady"}
    )

    lexical_coverage = known_direction / total if total else 0.0
    negation_polarity = (
        1.0 if supported == comparable and comparable > 0
        else (
            (supported / (supported + conflict_count))
            if supported + conflict_count > 0
            else 0.35
        )
    )
    numeric_consistency = supported / total if total else 0.0
    comparable_ratio = comparable / total if total else 0.0

    if conflicts:
        verdict = "contradiction"
        confidence = (
            0.62
            + 0.18 * (conflict_count / max(1, total))
            + 0.10 * lexical_coverage
            + 0.08 * comparable_ratio
        )
        reason = "至少一个测值通道的方向或量级与时窗读数冲突"
    elif total == 0:
        verdict = "neutral"
        confidence = 0.28
        reason = "未抽取到风速、浪高、能见度或传感器状态的可核验陈述"
    elif supported == total and total > 0:
        verdict = "entailment"
        confidence = (
            0.55
            + 0.16 * numeric_consistency
            + 0.13 * negation_polarity
            + 0.10 * lexical_coverage
            + 0.04 * comparable_ratio
        )
        reason = "全部测值陈述均与时窗读数方向及量级相容"
    else:
        verdict = "neutral"
        confidence = (
            0.30
            + 0.16 * lexical_coverage
            + 0.12 * negation_polarity
            + 0.10 * numeric_consistency
            + 0.08 * comparable_ratio
        )
        reason = "部分陈述缺少可比较证据、含推测语气或证据强度不足"

    confidence = round(min(0.99, max(0.10, confidence)), 3)
    return {
        "verdict": verdict,
        "confidence": confidence,
        "reason": reason,
        "scores": {
            "lexical_coverage": round(lexical_coverage, 3),
            "negation_polarity": round(negation_polarity, 3),
            "numeric_consistency": round(numeric_consistency, 3),
        },
        "claims": claims,
        "conflicts": conflicts,
    }
