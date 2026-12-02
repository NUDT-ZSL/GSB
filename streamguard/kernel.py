"""Watermark, catch-up, latency-ledger and double-talk sync kernel."""

from __future__ import annotations

import math
from typing import Any

from .config import MeetingConfig
from .metrics import build_slot_network_stats

UNDERRUN_CAUSES = (
    "insufficient_buffer",
    "catchup_rate_too_high",
    "packet_loss_exceeded",
)


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _event_signature_for_span(
    start_ms: float,
    end_ms: float,
    speech_events: list[dict[str, Any]],
    double_talk_events: list[dict[str, Any]],
) -> tuple[bool, list[str], list[str], str]:
    speech_ids = [
        event["id"]
        for event in speech_events
        if float(event["start_ms"]) < end_ms and float(event["end_ms"]) > start_ms
    ]
    dt_events = [
        event
        for event in double_talk_events
        if float(event["start_ms"]) < end_ms and float(event["end_ms"]) > start_ms
    ]
    dt_ids = [event["id"] for event in dt_events]
    parts = [
        f"S:{event['id']}@{float(event['start_ms']):.3f}-{float(event['end_ms']):.3f}"
        for event in speech_events
        if float(event["start_ms"]) < end_ms and float(event["end_ms"]) > start_ms
    ]
    parts.extend(
        f"D:{event['id']}@{float(event['start_ms']):.3f}-{float(event['end_ms']):.3f}"
        for event in dt_events
    )
    return bool(dt_events), dt_ids, speech_ids, "|".join(parts)


def _build_arrival_ticks(
    scenario: dict[str, Any], config: MeetingConfig
) -> tuple[list[int], list[float]]:
    tick_count = int(math.ceil(config.duration_s / config.chunk_s - 1e-12))
    counts = [0] * tick_count
    media_ms = [0.0] * tick_count
    for packet in scenario["audio_packets"]:
        if packet["lost"]:
            continue
        tick = int(math.floor(packet["arrival_ms"] / (config.chunk_s * 1000.0)))
        if 0 <= tick < tick_count:
            counts[tick] += 1
            media_ms[tick] += config.nominal_audio_interval_ms
    return counts, media_ms


def _constraint_row(
    *,
    slot_index: int,
    start_ms: float,
    end_ms: float,
    stats: Any,
    config: MeetingConfig,
    delay_s: float,
    water_s: float,
    remaining_speedup_s: float,
    double_talk: bool,
    dt_ids: list[str],
    speech_ids: list[str],
    event_signature: str,
) -> dict[str, Any]:
    duration_s = (end_ms - start_ms) / 1000.0
    minimum_ms = stats.minimum_buffer_ms
    aec_required_ms = config.aec_required_buffer_ms if double_talk else 0.0
    lower_ms = max(minimum_ms, aec_required_ms)
    remaining_delay_budget_ms = max(
        0.0, config.max_cumulative_delay_ms - delay_s * 1000.0
    )
    upper_ms = remaining_delay_budget_ms

    conflict_reason = ""
    if lower_ms > upper_ms + 1e-9:
        status = "infeasible"
        target_ms = lower_ms
        conflict_reason = (
            "lower>upper: "
            f"network_min={minimum_ms:.3f}ms, "
            f"aec_required={aec_required_ms:.3f}ms, "
            f"remaining_delay_budget={remaining_delay_budget_ms:.3f}ms; "
            "continuous-playback/AEC lower bound kept, delay upper bound not relaxed"
        )
    else:
        status = "feasible"
        target_ms = min(upper_ms, max(lower_ms, lower_ms + config.target_headroom_ms))

    target_s = target_ms / 1000.0
    lower_s = lower_ms / 1000.0
    cap_extra = config.effective_max_rate - 1.0
    budget_extra = (
        max(0.0, remaining_speedup_s) / duration_s if duration_s > 0 else 0.0
    )
    delay_gap = max(0.0, delay_s - target_s)
    water_headroom = max(0.0, water_s - lower_s)
    desired_extra = min(
        cap_extra,
        budget_extra,
        delay_gap / duration_s if duration_s > 0 else 0.0,
        water_headroom / duration_s if duration_s > 0 else 0.0,
    )
    desired_extra = max(0.0, desired_extra)
    denominator = config.rate_denominator
    max_numerator = int(
        math.floor(config.effective_max_rate * denominator + 1e-12)
    )
    numerator = denominator + int(
        math.floor(desired_extra * denominator + 1e-12)
    )
    numerator = min(max_numerator, max(denominator, numerator))
    rate = numerator / denominator
    pitch_cents = 1200.0 * math.log2(rate)
    planned_extra_s = (rate - 1.0) * duration_s

    return {
        "slot_index": slot_index,
        "start_ms": _round(start_ms, 3),
        "end_ms": _round(end_ms, 3),
        "duration_ms": _round(end_ms - start_ms, 3),
        "double_talk": double_talk,
        "double_talk_ids": dt_ids,
        "speech_ids": speech_ids,
        "event_signature": event_signature,
        "audio_sent_packets": stats.audio.sent_packets,
        "audio_received_packets": stats.audio.received_packets,
        "audio_lost_packets": stats.audio.lost_packets,
        "audio_loss_rate": _round(stats.audio.loss_rate),
        "audio_max_loss_run": stats.audio.max_loss_run,
        "audio_weighted_jitter_ms": _round(stats.audio.weighted_jitter_ms),
        "audio_jitter_p95_ms": _round(stats.audio.jitter_p95_ms),
        "audio_interval_samples": stats.audio.interval_samples,
        "audio_mean_arrival_delay_ms": _round(
            stats.audio.mean_arrival_delay_ms
        ),
        "video_sent_packets": stats.video.sent_packets,
        "video_received_packets": stats.video.received_packets,
        "video_lost_packets": stats.video.lost_packets,
        "video_loss_rate": _round(stats.video.loss_rate),
        "video_max_loss_run": stats.video.max_loss_run,
        "video_weighted_jitter_ms": _round(stats.video.weighted_jitter_ms),
        "video_jitter_p95_ms": _round(stats.video.jitter_p95_ms),
        "video_mean_arrival_delay_ms": _round(
            stats.video.mean_arrival_delay_ms
        ),
        "loss_guard_ms": _round(stats.loss_guard_ms),
        "minimum_buffer_ms": _round(minimum_ms),
        "aec_required_buffer_ms": _round(aec_required_ms),
        "lower_buffer_ms": _round(lower_ms),
        "upper_buffer_ms": _round(upper_ms),
        "target_buffer_ms": _round(target_ms),
        "status": status,
        "conflict_reason": conflict_reason,
        "planned_rate_num": numerator,
        "planned_rate_den": denominator,
        "planned_rate": _round(rate),
        "pitch_shift_cents": _round(pitch_cents),
        "_planned_extra_s": planned_extra_s,
        "_remaining_delay_budget_ms": remaining_delay_budget_ms,
    }


def _underrun_cause(
    config: MeetingConfig,
    stats: Any,
    planned_rate: float,
    water_s: float,
    lower_s: float,
) -> str:
    if (
        stats.audio.loss_rate >= config.loss_underrun_threshold
        or stats.audio.max_loss_run >= config.loss_underrun_min_run
    ):
        return "packet_loss_exceeded"
    if planned_rate > 1.0 + 1e-12 and water_s <= lower_s + config.chunk_s:
        return "catchup_rate_too_high"
    return "insufficient_buffer"


def _start_underrun(
    state: Any,
    *,
    underrun_number: int,
    slot_index: int,
    time_ms: float,
    cause: str,
    stats: Any,
    planned_rate: float,
    water_s: float,
    lower_s: float,
    dt_ids: list[str],
) -> dict[str, Any]:
    underrun = {
        "id": f"UR{underrun_number:04d}",
        "slot_index": slot_index,
        "start_ms": _round(time_ms, 3),
        "end_ms": None,
        "duration_ms": None,
        "cause": cause,
        "loss_rate": _round(stats.audio.loss_rate),
        "max_loss_run": stats.audio.max_loss_run,
        "rate_at_trigger": _round(planned_rate),
        "water_at_trigger_ms": _round(water_s * 1000.0),
        "lower_buffer_ms": _round(lower_s * 1000.0),
        "double_talk_ids": list(dt_ids),
        "detail": (
            "loss rate/run exceeded trigger"
            if cause == "packet_loss_exceeded"
            else (
                "active speed-up consumed buffer below lower bound"
                if cause == "catchup_rate_too_high"
                else "watermark fell below continuous-play lower bound"
            )
        ),
    }
    state.underruns.append(underrun)
    state.buffering = True
    state.buffering_start_s = time_ms / 1000.0
    state.active_underrun_id = underrun["id"]
    return underrun


def _finish_underrun(state: Any, time_ms: float) -> None:
    if state.active_underrun_id is None:
        return
    for underrun in state.underruns:
        if underrun["id"] == state.active_underrun_id:
            underrun["end_ms"] = _round(time_ms, 3)
            underrun["duration_ms"] = _round(
                max(0.0, time_ms - float(underrun["start_ms"])), 3
            )
            break
    state.active_underrun_id = None
    state.buffering_start_s = None
    state.buffering = False


def _simulate(
    scenario: dict[str, Any],
    config: MeetingConfig,
    stats_rows: list[Any],
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    arrival_counts, arrival_media_ms = _build_arrival_ticks(scenario, config)
    tick_s = config.chunk_s
    slot_ticks = int(round(config.slot_s / tick_s))
    total_ticks = int(math.ceil(config.duration_s / tick_s - 1e-12))
    underruns: list[dict[str, Any]] = []

    class State:
        pass

    state = State()
    state.water_s = config.initial_buffer_ms / 1000.0
    state.delay_s = config.initial_buffer_ms / 1000.0
    state.buffering = False
    state.buffering_start_s = None
    state.active_underrun_id = None
    state.step_remainder = 0
    state.planned_extra_s = 0.0
    state.actual_extra_s = 0.0
    state.underruns = underruns
    underrun_number = 0
    ledger: list[dict[str, Any]] = []
    rate_rows: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    speech_events = scenario["event_timeline"]["speech_events"]
    double_talk_events = scenario["event_timeline"]["double_talk_events"]

    for slot_index, stats in enumerate(stats_rows):
        start_tick = slot_index * slot_ticks
        end_tick = min(total_ticks, start_tick + slot_ticks)
        if start_tick >= total_ticks:
            break
        double_talk, dt_ids, speech_ids, event_signature = _event_signature_for_span(
            stats.start_ms, stats.end_ms, speech_events, double_talk_events
        )
        row = _constraint_row(
            slot_index=slot_index,
            start_ms=stats.start_ms,
            end_ms=stats.end_ms,
            stats=stats,
            config=config,
            delay_s=state.delay_s,
            water_s=state.water_s,
            remaining_speedup_s=max(
                0.0, config.max_total_speedup_s - state.planned_extra_s
            ),
            double_talk=double_talk,
            dt_ids=dt_ids,
            speech_ids=speech_ids,
            event_signature=event_signature,
        )
        decisions.append(row)
        start_water_ms = state.water_s * 1000.0
        start_delay_ms = state.delay_s * 1000.0
        min_water_s = state.water_s
        stall_ms = 0.0
        catchup_ms = 0.0
        stall_ticks = 0
        play_ticks = 0
        source_samples_total = 0
        output_samples_total = 0
        actual_extra_slot_s = 0.0
        slot_underrun_ids: list[str] = []
        active_ids: list[str] = []
        arrivals_in_slot = 0
        media_added_ms = 0.0
        lower_s = float(row["lower_buffer_ms"]) / 1000.0
        target_s = float(row["target_buffer_ms"]) / 1000.0
        rate_num = int(row["planned_rate_num"])
        rate_den = int(row["planned_rate_den"])
        planned_rate = rate_num / rate_den
        denominator_accumulator = state.step_remainder

        for tick in range(start_tick, end_tick):
            time_ms = tick * tick_s * 1000.0
            arrivals = arrival_counts[tick]
            if arrivals:
                arrivals_in_slot += arrivals
                media_added_ms += arrival_media_ms[tick]
                state.water_s += arrival_media_ms[tick] / 1000.0

            if state.active_underrun_id is not None:
                active_ids.append(state.active_underrun_id)

            if state.buffering:
                stall_ms += tick_s * 1000.0
                stall_ticks += 1
                state.delay_s += tick_s
                min_water_s = min(min_water_s, state.water_s)
                if state.water_s + 1e-12 >= max(lower_s, target_s):
                    _finish_underrun(state, (tick + 1) * tick_s * 1000.0)
                continue

            if state.water_s <= lower_s + 1e-12:
                cause = _underrun_cause(
                    config, stats, planned_rate, state.water_s, lower_s
                )
                underrun_number += 1
                underrun = _start_underrun(
                    state,
                    underrun_number=underrun_number,
                    slot_index=slot_index,
                    time_ms=time_ms,
                    cause=cause,
                    stats=stats,
                    planned_rate=planned_rate,
                    water_s=state.water_s,
                    lower_s=lower_s,
                    dt_ids=row["double_talk_ids"],
                )
                slot_underrun_ids.append(underrun["id"])
                active_ids.append(underrun["id"])
                stall_ms += tick_s * 1000.0
                stall_ticks += 1
                state.delay_s += tick_s
                min_water_s = min(min_water_s, state.water_s)
                continue

            numerator = denominator_accumulator + config.playout_chunk_samples * rate_num
            source_samples = numerator // rate_den
            denominator_accumulator = numerator % rate_den
            consumed_s = source_samples / config.sample_rate_hz
            if state.water_s - consumed_s < lower_s - 1e-12:
                cause = _underrun_cause(
                    config, stats, planned_rate, state.water_s, lower_s
                )
                underrun_number += 1
                underrun = _start_underrun(
                    state,
                    underrun_number=underrun_number,
                    slot_index=slot_index,
                    time_ms=time_ms,
                    cause=cause,
                    stats=stats,
                    planned_rate=planned_rate,
                    water_s=state.water_s,
                    lower_s=lower_s,
                    dt_ids=row["double_talk_ids"],
                )
                slot_underrun_ids.append(underrun["id"])
                active_ids.append(underrun["id"])
                stall_ms += tick_s * 1000.0
                stall_ticks += 1
                state.delay_s += tick_s
                min_water_s = min(min_water_s, state.water_s)
                continue

            state.water_s = max(0.0, state.water_s - consumed_s)
            extra_s = max(
                0.0, (source_samples - config.playout_chunk_samples)
                / config.sample_rate_hz
            )
            state.delay_s = max(0.0, state.delay_s - extra_s)
            state.actual_extra_s += extra_s
            actual_extra_slot_s += extra_s
            catchup_ms += extra_s * 1000.0
            source_samples_total += source_samples
            output_samples_total += config.playout_chunk_samples
            play_ticks += 1
            min_water_s = min(min_water_s, state.water_s)
            if state.water_s <= lower_s + 1e-12:
                cause = _underrun_cause(
                    config, stats, planned_rate, state.water_s, lower_s
                )
                underrun_number += 1
                underrun = _start_underrun(
                    state,
                    underrun_number=underrun_number,
                    slot_index=slot_index,
                    time_ms=(tick + 1) * tick_s * 1000.0,
                    cause=cause,
                    stats=stats,
                    planned_rate=planned_rate,
                    water_s=state.water_s,
                    lower_s=lower_s,
                    dt_ids=row["double_talk_ids"],
                )
                slot_underrun_ids.append(underrun["id"])

        state.step_remainder = denominator_accumulator
        state.planned_extra_s += float(row["_planned_extra_s"])
        effective_rate = (
            source_samples_total / output_samples_total
            if output_samples_total
            else 0.0
        )
        end_delay_ms = max(0.0, state.delay_s * 1000.0)
        ledger_row = {
            "slot_index": slot_index,
            "start_ms": row["start_ms"],
            "end_ms": row["end_ms"],
            "start_water_ms": _round(start_water_ms),
            "end_water_ms": _round(state.water_s * 1000.0),
            "min_water_ms": _round(min_water_s * 1000.0),
            "start_delay_ms": _round(start_delay_ms),
            "end_delay_ms": _round(end_delay_ms),
            "delay_delta_ms": _round(end_delay_ms - start_delay_ms),
            "stall_ms": _round(stall_ms),
            "catchup_ms": _round(catchup_ms),
            "stall_ticks": stall_ticks,
            "play_ticks": play_ticks,
            "audio_arrivals": arrivals_in_slot,
            "audio_media_added_ms": _round(media_added_ms),
            "source_samples": source_samples_total,
            "output_samples": output_samples_total,
            "effective_rate": _round(effective_rate),
            "underrun_count": len(slot_underrun_ids),
            "underrun_ids": slot_underrun_ids,
            "active_underrun_ids": sorted(set(active_ids)),
            "lower_buffer_ms": row["lower_buffer_ms"],
            "target_buffer_ms": row["target_buffer_ms"],
            "planned_rate": row["planned_rate"],
            "actual_extra_s": _round(actual_extra_slot_s),
            "cumulative_planned_speedup_s": _round(state.planned_extra_s),
            "cumulative_actual_speedup_s": _round(state.actual_extra_s),
        }
        ledger.append(ledger_row)
        rate_rows.append(
            {
                "slot_index": slot_index,
                "start_ms": row["start_ms"],
                "end_ms": row["end_ms"],
                "rate_num": rate_num,
                "rate_den": rate_den,
                "rate": row["planned_rate"],
                "pitch_shift_cents": row["pitch_shift_cents"],
                "effective_rate": _round(effective_rate),
                "planned_extra_s": _round(float(row["_planned_extra_s"])),
                "actual_extra_s": _round(actual_extra_slot_s),
                "cumulative_planned_speedup_s": _round(state.planned_extra_s),
                "cumulative_actual_speedup_s": _round(state.actual_extra_s),
                "speedup_cap_rate": _round(config.effective_max_rate),
            }
        )

    if state.buffering:
        _finish_underrun(state, config.duration_s * 1000.0)
    return decisions, ledger, underruns, rate_rows


def build_sync_checks(
    scenario: dict[str, Any],
    config: MeetingConfig,
    decisions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    for event in scenario["event_timeline"]["double_talk_events"]:
        event_start = float(event["start_ms"])
        event_end = float(event["end_ms"])
        offset_ms = config.baseline_av_offset_ms
        for decision in decisions:
            if float(decision["start_ms"]) >= event_end:
                break
            if float(decision["end_ms"]) <= event_start:
                continue
            overlap_start = max(event_start, float(decision["start_ms"]))
            overlap_end = min(event_end, float(decision["end_ms"]))
            overlap_ms = max(0.0, overlap_end - overlap_start)
            if overlap_ms <= 1e-12:
                continue
            rate = float(decision["planned_rate"])
            induced_ms = (
                (rate - 1.0)
                * overlap_ms
                * (1.0 - config.video_speedup_follow_ratio)
            )
            offset_ms += induced_ms
            aec_required_ms = float(decision["aec_required_buffer_ms"])
            lower_ms = float(decision["lower_buffer_ms"])
            aec_buffer_ok = lower_ms + 1e-9 >= aec_required_ms
            av_sync_ok = offset_ms <= config.av_sync_tolerance_ms + 1e-9
            causes: list[str] = []
            if not av_sync_ok:
                causes.append("av_offset_exceeds_tolerance")
            if not aec_buffer_ok:
                causes.append("aec_lower_bound_conflict")
            echo_aligned = aec_buffer_ok and av_sync_ok
            checks.append(
                {
                    "slot_index": decision["slot_index"],
                    "start_ms": _round(overlap_start, 3),
                    "end_ms": _round(overlap_end, 3),
                    "double_talk_id": event["id"],
                    "speakers": "+".join(event["speakers"]),
                    "rate_num": decision["planned_rate_num"],
                    "rate_den": decision["planned_rate_den"],
                    "rate": _round(rate),
                    "rate_induced_offset_increment_ms": _round(induced_ms),
                    "recomputed_av_offset_ms": _round(offset_ms),
                    "av_sync_tolerance_ms": config.av_sync_tolerance_ms,
                    "aec_delay_ms": config.aec_delay_ms,
                    "aec_required_buffer_ms": _round(aec_required_ms),
                    "selected_lower_buffer_ms": _round(lower_ms),
                    "aec_buffer_ok": aec_buffer_ok,
                    "av_sync_ok": av_sync_ok,
                    "echo_reference_aligned": echo_aligned,
                    "warning": not echo_aligned,
                    "warning_causes": causes,
                }
            )
    warnings = [row for row in checks if row["warning"]]
    return checks, warnings


def run_kernel(
    scenario: dict[str, Any], config: MeetingConfig
) -> dict[str, Any]:
    stats_rows = build_slot_network_stats(scenario, config)
    decisions, ledger, underruns, rate_curve = _simulate(
        scenario, config, stats_rows
    )
    sync_checks, sync_warnings = build_sync_checks(scenario, config, decisions)

    public_decisions = [
        {key: value for key, value in row.items() if not key.startswith("_")}
        for row in decisions
    ]
    infeasible = [
        {
            "slot_index": row["slot_index"],
            "start_ms": row["start_ms"],
            "end_ms": row["end_ms"],
            "lower_buffer_ms": row["lower_buffer_ms"],
            "upper_buffer_ms": row["upper_buffer_ms"],
            "target_buffer_ms": row["target_buffer_ms"],
            "reason": row["conflict_reason"],
        }
        for row in public_decisions
        if row["status"] == "infeasible"
    ]
    total_underruns = len(underruns)
    cause_counts = {cause: 0 for cause in UNDERRUN_CAUSES}
    for underrun in underruns:
        cause_counts[underrun["cause"]] += 1
    max_delay_ms = max((row["end_delay_ms"] for row in ledger), default=0.0)
    min_water_ms = min((row["min_water_ms"] for row in ledger), default=0.0)
    max_rate = max((row["rate"] for row in rate_curve), default=1.0)
    peak_pitch = max((abs(row["pitch_shift_cents"]) for row in rate_curve), default=0.0)

    summary = {
        "seed": config.seed,
        "scenario_fingerprint": scenario["fingerprint"],
        "event_signature": scenario["event_signature"],
        "slot_count": len(public_decisions),
        "double_talk_slot_count": sum(
            1 for row in public_decisions if row["double_talk"]
        ),
        "infeasible_slot_count": len(infeasible),
        "infeasible_slots": infeasible,
        "underrun_count": total_underruns,
        "underrun_cause_counts": cause_counts,
        "sync_warning_count": len(sync_warnings),
        "max_cumulative_delay_ms": _round(max_delay_ms),
        "min_observed_water_ms": _round(min_water_ms),
        "peak_rate": _round(max_rate),
        "peak_pitch_shift_cents": _round(peak_pitch),
        "planned_speedup_total_s": _round(
            rate_curve[-1]["cumulative_planned_speedup_s"] if rate_curve else 0.0
        ),
        "actual_speedup_total_s": _round(
            rate_curve[-1]["cumulative_actual_speedup_s"] if rate_curve else 0.0
        ),
        "config": {
            "initial_buffer_ms": config.initial_buffer_ms,
            "aec_delay_ms": config.aec_delay_ms,
            "aec_required_buffer_ms": config.aec_required_buffer_ms,
            "max_speedup_rate": config.max_speedup_rate,
            "effective_max_rate": _round(config.effective_max_rate),
            "pitch_tolerance_cents": config.pitch_tolerance_cents,
            "max_total_speedup_s": config.max_total_speedup_s,
            "max_cumulative_delay_ms": config.max_cumulative_delay_ms,
            "av_sync_tolerance_ms": config.av_sync_tolerance_ms,
        },
    }
    return {
        "network_stats": [row.to_dict() for row in stats_rows],
        "slot_decisions": public_decisions,
        "rate_curve": rate_curve,
        "latency_ledger": ledger,
        "underruns": underruns,
        "sync_checks": sync_checks,
        "sync_warnings": sync_warnings,
        "summary": summary,
    }
