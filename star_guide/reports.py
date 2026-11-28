"""Human- and machine-readable reports derived from an engine result."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .engine import EngineResult, SessionData
from .model import (
    MEMORY_GAIN_MULTIPLIER,
    MODEL_SPEC,
    PROMPT_BUDGET,
    PROMPT_THRESHOLD,
    SEASON_LABELS_ZH,
    STATE_PROMPTED,
    STATE_LABELS_ZH,
)


def _candidate_basis(result: EngineResult, constellation_id: str) -> dict[str, Any] | None:
    for step in reversed(result.steps):
        for item in step["visibility_audit"]:
            if item["constellation"] == constellation_id and item["candidate"]:
                return {
                    "step": step["step"],
                    "wall_time_utc": step["wall_time_utc"],
                    "center_altitude_deg": item["center_altitude_deg"],
                    "visible_star_ids": item["visible_star_ids"],
                    "visible_bodies": item["visible_bodies"],
                    "criteria": item["criteria"],
                }
    return None


def _exclusion_summary(result: EngineResult, constellation_id: str) -> dict[str, Any]:
    reasons: Counter[str] = Counter()
    latest_evidence: dict[str, Any] | None = None
    for step in result.steps:
        for item in step["visibility_audit"]:
            if item["constellation"] == constellation_id and not item["candidate"]:
                reasons[item["reason"]] += 1
                latest_evidence = {
                    "step": step["step"],
                    "wall_time_utc": step["wall_time_utc"],
                    "center_altitude_deg": item["center_altitude_deg"],
                    "visible_star_ids": item["visible_star_ids"],
                    "stars": item["stars"],
                    "visible_bodies": item["visible_bodies"],
                    "reason": item["reason"],
                    "criteria": item["criteria"],
                }
    if latest_evidence is None:
        return {"reasons": {}, "evidence": None, "category": "unknown"}
    stars = latest_evidence["stars"]
    any_magnitude_visible = any(star["magnitude_visible"] for star in stars)
    if latest_evidence["reason"] == "constellation_center_below_horizon":
        category = "horizon_occluded"
    elif stars and not any_magnitude_visible:
        category = "magnitude_out_of_range"
    elif latest_evidence["reason"] in ("no_visible_star", "insufficient_visible_stars"):
        category = "insufficient_visible_stars"
    else:
        category = latest_evidence["reason"]
    return {
        "reasons": dict(sorted(reasons.items())),
        "category": category,
        "evidence": latest_evidence,
    }


def _classify_missed(
    result: EngineResult,
    constellation_id: str,
    deferred_by_constellation: dict[str, list[dict[str, Any]]],
) -> tuple[str, str, list[str]]:
    final_alert = result.final_state["alert"][constellation_id]
    final_state = result.final_state["states"][constellation_id]
    deferred_reasons = [item["reason"] for item in deferred_by_constellation.get(constellation_id, [])]
    introduced = constellation_id in result.memory
    delivered = any(
        prompt["constellation"] == constellation_id for prompt in result.prompts
    )
    if delivered:
        return "prompted", "已提示", ["delivered"]
    if constellation_id in result.observed:
        return (
            "memory_suppressed",
            "记忆抑制",
            [
                "observed_before_prompt",
                "actual_attention_skips_alert_gain",
                f"gain_multiplier={MEMORY_GAIN_MULTIPLIER}",
            ],
        )
    if introduced and final_alert < PROMPT_THRESHOLD:
        return (
            "memory_suppressed",
            "记忆抑制",
            [f"gain_multiplier={MEMORY_GAIN_MULTIPLIER}", "introduced_before_threshold"],
        )
    if "budget_exhausted" in deferred_reasons or final_state == STATE_PROMPTED:
        return (
            "budget_exhausted",
            "预算不足",
            deferred_reasons or ["prompt_ready_without_remaining_budget"],
        )
    if final_alert < PROMPT_THRESHOLD:
        return (
            "threshold_not_reached",
            "始终未达阈值",
            [f"final_alert={final_alert:.9f}", f"threshold={PROMPT_THRESHOLD}"],
        )
    return (
        "budget_exhausted",
        "预算不足",
        deferred_reasons or ["prompt_window_unavailable"],
    )


def build_report(result: EngineResult, session: SessionData) -> dict[str, Any]:
    season = session.session["season"]
    latitude = session.session["latitude_deg"]
    representatives = [
        item
        for item in session.constellation_map.values()
        if item["season"] == season
    ]
    representative_ids = {item["id"] for item in representatives}
    observable_ids = sorted(result.candidates_seen & representative_ids)
    prompted_ids = {prompt["constellation"] for prompt in result.prompts}
    observed_representatives = sorted(result.observed & representative_ids)
    covered = set(observed_representatives) | prompted_ids

    deferred_by_constellation: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in result.deferred_prompts:
        deferred_by_constellation[item["constellation"]].append(item)

    missed: list[dict[str, Any]] = []
    for constellation_id in observable_ids:
        if constellation_id in covered:
            continue
        reason, reason_zh, evidence = _classify_missed(
            result, constellation_id, deferred_by_constellation
        )
        constellation = session.constellation_map[constellation_id]
        missed.append(
            {
                "constellation": constellation_id,
                "name_zh": constellation["name_zh"],
                "representative_strength": constellation["representative_strength"],
                "reason": reason,
                "reason_zh": reason_zh,
                "evidence": evidence,
                "final_alert": round(result.final_state["alert"][constellation_id], 9),
                "final_state": result.final_state["states"][constellation_id],
                "introduced": constellation_id in result.memory,
            }
        )

    unguided: list[dict[str, Any]] = []
    for constellation_id in observable_ids:
        if constellation_id in prompted_ids:
            continue
        reason, reason_zh, evidence = _classify_missed(
            result, constellation_id, deferred_by_constellation
        )
        constellation = session.constellation_map[constellation_id]
        unguided.append(
            {
                "constellation": constellation_id,
                "name_zh": constellation["name_zh"],
                "representative_strength": constellation["representative_strength"],
                "reason": reason,
                "reason_zh": reason_zh,
                "evidence": evidence,
                "observed": constellation_id in result.observed,
                "final_alert": round(result.final_state["alert"][constellation_id], 9),
                "final_state": result.final_state["states"][constellation_id],
                "introduced": constellation_id in result.memory,
            }
        )

    non_observable: list[dict[str, Any]] = []
    for constellation_id in sorted(representative_ids - set(observable_ids)):
        constellation = session.constellation_map[constellation_id]
        exclusion = _exclusion_summary(result, constellation_id)
        non_observable.append(
            {
                "constellation": constellation_id,
                "name_zh": constellation["name_zh"],
                "representative_strength": constellation["representative_strength"],
                "category": exclusion["category"],
                "reason_counts": exclusion["reasons"],
                "evidence": exclusion["evidence"],
            }
        )

    prompt_by_id = {prompt["prompt_id"]: prompt for prompt in result.prompts}
    deferred_summary: dict[str, dict[str, Any]] = {}
    for item in result.deferred_prompts:
        key = f"{item['constellation']}:{item['reason']}"
        entry = deferred_summary.setdefault(
            key,
            {
                "constellation": item["constellation"],
                "name_zh": item["name_zh"],
                "reason": item["reason"],
                "reason_zh": item["reason_zh"],
                "count": 0,
                "first_step": item["step"],
                "last_step": item["step"],
                "winner_ids": [],
            },
        )
        entry["count"] += 1
        entry["last_step"] = item["step"]
        if item["winner"] and item["winner"] not in entry["winner_ids"]:
            entry["winner_ids"].append(item["winner"])

    memory_hits: dict[str, dict[str, Any]] = {}
    for step in result.steps:
        for hit in step["memory_hits"]:
            entry = memory_hits.setdefault(
                hit["constellation"],
                {
                    "constellation": hit["constellation"],
                    "count": 0,
                    "first_step": step["step"],
                    "last_step": step["step"],
                    "sources": hit["memory_sources"],
                    "gain_multiplier": hit["gain_multiplier"],
                    "still_in_candidate_set": True,
                },
            )
            entry["count"] += 1
            entry["last_step"] = step["step"]

    memory_records = [
        result.memory[constellation_id] for constellation_id in sorted(result.memory)
    ]
    observed_rep_ids = set(observed_representatives)
    memory_report = {
        "policy": {
            "introduced_sources": ["prompt", "observed"],
            "memory_gain_multiplier": MEMORY_GAIN_MULTIPLIER,
            "memory_hits_are_never_removed_from_candidate_set": True,
            "unintroduced_representatives_bypass_suppression": True,
        },
        "records": memory_records,
        "hit_aggregates": [memory_hits[key] for key in sorted(memory_hits)],
        "prompt_memory_count": sum(
            1 for record in memory_records if "prompt" in record["sources"]
        ),
        "observed_memory_count": sum(
            1 for record in memory_records if "observed" in record["sources"]
        ),
        "observed_representatives": sorted(observed_rep_ids),
    }

    coverage_ratio = (
        len(covered & set(observable_ids)) / len(observable_ids)
        if observable_ids
        else 0.0
    )
    exploration_ratio = (
        len(set(observed_representatives) & set(observable_ids)) / len(observable_ids)
        if observable_ids
        else 0.0
    )
    prompt_ratio = (
        len(set(prompted_ids) & set(observable_ids)) / len(observable_ids)
        if observable_ids
        else 0.0
    )
    coverage = {
        "groups": [
            {
                "season": season,
                "season_zh": SEASON_LABELS_ZH[season],
                "latitude_deg": latitude,
                "group_key": f"{season}|{latitude:.2f}",
                "representative_count": len(representative_ids),
                "observable_count": len(observable_ids),
                "observed_count": len(observed_representatives),
                "prompted_count": len(prompted_ids & representative_ids),
                "covered_count": len(covered & representative_ids),
                "exploration_ratio": round(exploration_ratio, 9),
                "prompt_coverage_ratio": round(prompt_ratio, 9),
                "coverage_ratio": round(coverage_ratio, 9),
            }
        ],
        "observable_representative_ids": observable_ids,
        "observed_representative_ids": observed_representatives,
        "prompted_representative_ids": sorted(prompted_ids & representative_ids),
        "covered_representative_ids": sorted(covered & representative_ids),
        "unguided_representatives": unguided,
        "uncovered_representatives": missed,
        "excluded_representatives": non_observable,
    }

    candidate_basis = {
        constellation_id: _candidate_basis(result, constellation_id)
        for constellation_id in observable_ids
    }
    prompts_public = []
    for prompt in result.prompts:
        prompts_public.append(
            {
                **prompt,
                "level_zh": prompt["level_zh"],
            }
        )

    transition_counts: Counter[str] = Counter(
        f"{item['from_state']}->{item['to_state']}" for item in result.transitions
    )
    report = {
        "schema_version": 1,
        "session": result.session,
        "model": MODEL_SPEC,
        "summary": {
            "processed_steps": len(result.steps),
            "candidate_count": len(observable_ids),
            "observed_count": len(result.observed),
            "prompt_count": len(result.prompts),
            "prompt_budget": PROMPT_BUDGET,
            "deferred_prompt_records": len(result.deferred_prompts),
            "transition_count": len(result.transitions),
            "coverage_ratio": round(coverage_ratio, 9),
            "exploration_ratio": round(exploration_ratio, 9),
            "prompt_coverage_ratio": round(prompt_ratio, 9),
        },
        "stats": result.stats,
        "state_labels": STATE_LABELS_ZH,
        "state_transitions": result.transitions,
        "transition_counts": dict(sorted(transition_counts.items())),
        "prompts": prompts_public,
        "deferred_prompts": result.deferred_prompts,
        "deferred_prompt_summary": [
            deferred_summary[key] for key in sorted(deferred_summary)
        ],
        "memory": memory_report,
        "coverage": coverage,
        "candidate_visibility_basis": candidate_basis,
        "prompt_truth_echo": {
            "prompt_ids": sorted(prompt_by_id),
            "targets": [prompt["constellation"] for prompt in result.prompts],
            "levels": [prompt["level"] for prompt in result.prompts],
        },
    }
    return report


def build_timeline(result: EngineResult, report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "ok": True,
        "session": result.session,
        "model": MODEL_SPEC,
        "summary": report["summary"],
        "stats": result.stats,
        "steps": result.steps,
    }


def build_failure_payload(
    error: Any,
    partial: dict[str, Any] | None,
    *,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    steps = [] if partial is None else partial.get("steps", [])
    return {
        "schema_version": 1,
        "ok": False,
        "error": error.as_dict(),
        "session": session,
        "processed_steps": len(steps),
        "diagnostics_preserved": True,
        "steps": steps,
    }
