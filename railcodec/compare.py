"""Configuration grid, per-station comparison and recommendation."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from .engine import SimulationBundle, run_scenario
from .model import Scenario, TableConfig


POLICY_RANK = {
    "protect_hot": 0,
    "insert_absent": 1,
    "literal_only": 2,
    "always_insert": 3,
}


def _station_bundle(bundle: SimulationBundle, station_code: str) -> SimulationBundle:
    """Return a lightweight station-only view for metric calculation."""

    return SimulationBundle(
        scenario=bundle.scenario,
        case_name=f"{bundle.case_name}:{station_code}",
        timeline=[item for item in bundle.timeline if item["station_code"] == station_code],
        evictions=[item for item in bundle.evictions if item["station_code"] == station_code],
        rejections=[item for item in bundle.rejections if item["station_code"] == station_code],
        blocks=[item for item in bundle.blocks if item["station_code"] == station_code],
        station_summaries=[
            item
            for item in bundle.station_summaries
            if item["station_code"] == station_code
        ],
        global_stats={
            **bundle.global_stats,
            "blocked_message_count": 0,
            "blocked_message_ids": [],
            "blocked_field_count": 0,
            "encoder_eviction_count": 0,
            "decoder_eviction_count": 0,
        },
    )


def metrics_for_station(bundle: SimulationBundle, station_code: str) -> dict[str, Any]:
    station = _station_bundle(bundle, station_code)
    blocked_message_ids = list(
        dict.fromkeys(item["message_id"] for item in station.blocks)
    )
    late_count = sum(1 for item in station.timeline if item["late"])
    dynamic_references = sum(
        1
        for item in station.timeline
        for field in item["field_results"]
        if field["representation"] == "dynamic"
    )
    static_references = sum(
        1
        for item in station.timeline
        for field in item["field_results"]
        if field["representation"] == "static"
    )
    literal_fields = sum(
        1
        for item in station.timeline
        for field in item["field_results"]
        if field["representation"] == "literal"
    )
    categories: dict[str, int] = {}
    for block in station.blocks:
        category = block["attribution"]["category"]
        categories[category] = categories.get(category, 0) + 1
    config = (
        station.timeline[0]["config"]
        if station.timeline
        else bundle.scenario.config_for_station(station_code).as_dict()
    )
    return {
        "message_count": len(station.timeline),
        "blocked_message_count": len(blocked_message_ids),
        "blocked_message_ids": blocked_message_ids,
        "blocked_field_count": len(station.blocks),
        "insertion_pressure_count": categories.get("insertion_pressure", 0),
        "capacity_shortage_count": categories.get("capacity_shortage", 0),
        "state_desynchronization_count": categories.get("state_desynchronization", 0),
        "dynamic_reference_count": dynamic_references,
        "static_reference_count": static_references,
        "literal_count": literal_fields,
        "late_message_count": late_count,
        "encoder_eviction_count": sum(
            1 for item in station.evictions if item["side"] == "encoder"
        ),
        "decoder_eviction_count": sum(
            1 for item in station.evictions if item["side"] == "decoder"
        ),
        "decoder_rejection_count": sum(
            1 for item in station.rejections if item["side"] == "decoder"
        ),
        "encoder_peak_used_bytes": max(
            (item["encoder_table"]["used_bytes"] for item in station.timeline),
            default=0,
        ),
        "decoder_peak_used_bytes": max(
            (item["decoder_table"]["used_bytes"] for item in station.timeline),
            default=0,
        ),
        "encoder_capacity": config["encoder_dynamic_table_capacity"],
        "decoder_capacity": config["decoder_dynamic_table_capacity"],
        "max_capacity": config["max_table_capacity"],
        "insertion_policy": config["insertion_policy"],
        "total_capacity_bytes": (
            config["encoder_dynamic_table_capacity"]
            + config["decoder_dynamic_table_capacity"]
        ),
    }


def _capacity_modes(base: TableConfig) -> list[tuple[str, int, int]]:
    max_capacity = base.max_capacity
    aligned = min(max_capacity, base.encoder_capacity)
    headroom = min(
        max_capacity,
        max(base.encoder_capacity, base.decoder_capacity) + 64,
    )
    modes = [
        ("baseline", base.encoder_capacity, base.decoder_capacity),
        ("decoder_aligned", base.encoder_capacity, aligned),
        ("headroom", headroom, headroom),
        ("decoder_max", base.encoder_capacity, max_capacity),
        ("both_max", max_capacity, max_capacity),
    ]
    unique: list[tuple[str, int, int]] = []
    seen: set[tuple[int, int]] = set()
    for name, encoder_capacity, decoder_capacity in modes:
        key = (encoder_capacity, decoder_capacity)
        if key in seen:
            continue
        seen.add(key)
        unique.append((name, encoder_capacity, decoder_capacity))
    return unique


def _candidate_configs(base: TableConfig) -> list[tuple[str, TableConfig]]:
    policies = [base.insertion_policy]
    for policy in ("protect_hot", "literal_only", "insert_absent", "always_insert"):
        if policy not in policies:
            policies.append(policy)
    candidates: list[tuple[str, TableConfig]] = []
    for mode_name, encoder_capacity, decoder_capacity in _capacity_modes(base):
        for policy in policies:
            config = TableConfig(
                encoder_capacity=encoder_capacity,
                decoder_capacity=decoder_capacity,
                max_capacity=base.max_capacity,
                insertion_policy=policy,
                eviction_policy=base.eviction_policy,
                hot_field_names=base.hot_field_names,
                entry_overhead_bytes=base.entry_overhead_bytes,
                late_threshold_seconds=base.late_threshold_seconds,
            )
            name = (
                f"{mode_name}|{policy}|enc{encoder_capacity}"
                f"|dec{decoder_capacity}"
            )
            candidates.append((name, config))
    return candidates


def _max_hot_table_bytes(bundle: SimulationBundle, station_code: str) -> int:
    base = bundle.scenario.config_for_station(station_code)
    peak = 0
    for record in bundle.timeline:
        if record["station_code"] != station_code:
            continue
        encoder_entries = record["encoder_table"]["entries_oldest_to_newest"]
        hot_bytes = sum(
            entry["size"]
            for entry in encoder_entries
            if entry["name"] in base.hot_field_names
        )
        peak = max(peak, hot_bytes)
    return peak


def compare_configurations(
    scenario: Scenario,
    baseline_bundle: SimulationBundle,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []

    for station_code in scenario.station_codes:
        base = scenario.config_for_station(station_code)
        baseline_metrics = metrics_for_station(baseline_bundle, station_code)
        baseline_row = {
            "station_code": station_code,
            "candidate": "baseline_actual",
            "source": "original_message_declarations",
            "is_baseline": True,
            **baseline_metrics,
            "blocked_message_delta_vs_baseline": 0,
            "blocked_field_delta_vs_baseline": 0,
            "dynamic_reference_delta_vs_baseline": 0,
            "capacity_delta_bytes": 0,
        }
        rows.append(baseline_row)

        station_messages = tuple(
            message
            for message in scenario.messages
            if message.station_code == station_code
        )
        station_scenario = replace(
            scenario,
            messages=station_messages,
            station_configs={station_code: base},
        )
        station_candidates: list[dict[str, Any]] = []
        for candidate_name, config in _candidate_configs(base):
            candidate_bundle = run_scenario(
                station_scenario,
                config_override=config,
                case_name=f"{station_code}:{candidate_name}",
            )
            metrics = metrics_for_station(candidate_bundle, station_code)
            row = {
                "station_code": station_code,
                "candidate": candidate_name,
                "source": "config_grid",
                "is_baseline": (
                    config.encoder_capacity == base.encoder_capacity
                    and config.decoder_capacity == base.decoder_capacity
                    and config.insertion_policy == base.insertion_policy
                ),
                **metrics,
                "blocked_message_delta_vs_baseline": (
                    baseline_metrics["blocked_message_count"]
                    - metrics["blocked_message_count"]
                ),
                "blocked_field_delta_vs_baseline": (
                    baseline_metrics["blocked_field_count"]
                    - metrics["blocked_field_count"]
                ),
                "dynamic_reference_delta_vs_baseline": (
                    metrics["dynamic_reference_count"]
                    - baseline_metrics["dynamic_reference_count"]
                ),
                "capacity_delta_bytes": (
                    metrics["total_capacity_bytes"]
                    - baseline_metrics["total_capacity_bytes"]
                ),
            }
            rows.append(row)
            station_candidates.append(row)

        recommendation = _choose_recommendation(
            station_code=station_code,
            base=base,
            baseline=baseline_metrics,
            candidates=station_candidates,
            hot_bytes=_max_hot_table_bytes(baseline_bundle, station_code),
        )
        recommendations.append(recommendation)

        # Candidate rows share the baseline deltas computed above so planners
        # can scan the table without joining two files.
        insertion_pressure = baseline_metrics["insertion_pressure_count"]
        capacity_shortage = baseline_metrics["capacity_shortage_count"]
        if insertion_pressure:
            recommendation["baseline_dominant_cause"] = "insertion_pressure"
        elif capacity_shortage:
            recommendation["baseline_dominant_cause"] = "capacity_shortage"
        else:
            recommendation["baseline_dominant_cause"] = "none"

    return {
        "policy_rank": POLICY_RANK,
        "rows": rows,
        "recommendations": recommendations,
    }


def _choose_recommendation(
    *,
    station_code: str,
    base: TableConfig,
    baseline: dict[str, Any],
    candidates: list[dict[str, Any]],
    hot_bytes: int,
) -> dict[str, Any]:
    eligible = [row for row in candidates if row["message_count"] > 0]
    if not eligible:
        return {
            "station_code": station_code,
            "error": "no candidate produced messages",
        }
    best = min(
        eligible,
        key=lambda row: (
            row["blocked_message_count"],
            row["blocked_field_count"],
            row["encoder_eviction_count"] + row["decoder_eviction_count"],
            -row["dynamic_reference_count"],
            row["total_capacity_bytes"],
            POLICY_RANK.get(row["insertion_policy"], 99),
            row["candidate"],
        ),
    )
    blocked_reduction = (
        baseline["blocked_message_count"] - best["blocked_message_count"]
    )
    field_reduction = baseline["blocked_field_count"] - best["blocked_field_count"]
    encoder_delta = best["encoder_capacity"] - baseline["encoder_capacity"]
    decoder_delta = best["decoder_capacity"] - baseline["decoder_capacity"]
    policy_changed = best["insertion_policy"] != baseline["insertion_policy"]

    rationale_zh = (
        f"在相同 {best['message_count']} 条站场消息上，基线阻塞 "
        f"{baseline['blocked_message_count']} 条消息/{baseline['blocked_field_count']} 个字段，"
        f"推荐配置阻塞 {best['blocked_message_count']} 条/{best['blocked_field_count']} 个，"
        f"消息减少 {blocked_reduction} 条、字段减少 {field_reduction} 个。"
    )
    if encoder_delta or decoder_delta:
        rationale_zh += (
            f"编码端容量变化 {encoder_delta:+d} 字节，解码端容量变化 "
            f"{decoder_delta:+d} 字节。"
        )
    if policy_changed:
        rationale_zh += (
            f"插入策略由 {baseline['insertion_policy']} 改为 "
            f"{best['insertion_policy']}。"
        )
    rationale_zh += (
        f"该配置保留 {best['dynamic_reference_count']} 个动态表引用；"
        f"双端逐出共 {best['encoder_eviction_count'] + best['decoder_eviction_count']} 次；"
        f"基线中插入挤出 {baseline['insertion_pressure_count']} 次、"
        f"容量不足 {baseline['capacity_shortage_count']} 次。"
    )
    if baseline["insertion_pressure_count"] > baseline["capacity_shortage_count"]:
        rationale_zh += (
            "基线阻塞主因是长尾新插入挤出热点字段；推荐配置在同等阻塞水平下"
            "选择逐出更少、仍保留动态复用的策略。"
        )
    elif baseline["capacity_shortage_count"] > 0:
        rationale_zh += "阻塞主因是声明容量不足，因此需要增加容量或避免插入长尾字段。"

    return {
        "station_code": station_code,
        "recommended_candidate": best["candidate"],
        "encoder_dynamic_table_capacity": best["encoder_capacity"],
        "decoder_dynamic_table_capacity": best["decoder_capacity"],
        "max_table_capacity": base.max_capacity,
        "insertion_policy": best["insertion_policy"],
        "eviction_policy": base.eviction_policy,
        "hot_field_names": list(base.hot_field_names),
        "baseline": {
            key: baseline[key]
            for key in (
                "blocked_message_count",
                "blocked_field_count",
                "insertion_pressure_count",
                "capacity_shortage_count",
                "dynamic_reference_count",
                "encoder_capacity",
                "decoder_capacity",
                "insertion_policy",
            )
        },
        "recommended": {
            key: best[key]
            for key in (
                "blocked_message_count",
                "blocked_field_count",
                "insertion_pressure_count",
                "capacity_shortage_count",
                "dynamic_reference_count",
                "encoder_capacity",
                "decoder_capacity",
                "insertion_policy",
                "decoder_eviction_count",
                "encoder_eviction_count",
                "decoder_rejection_count",
                "encoder_peak_used_bytes",
                "decoder_peak_used_bytes",
            )
        },
        "blocked_messages_reduced": blocked_reduction,
        "blocked_fields_reduced": field_reduction,
        "capacity_delta_bytes": {
            "encoder": encoder_delta,
            "decoder": decoder_delta,
        },
        "policy_changed": policy_changed,
        "max_co_resident_hot_bytes": hot_bytes,
        "rationale_zh": rationale_zh,
    }


def comparison_rows_for_csv(comparison: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "station_code": row["station_code"],
            "candidate": row["candidate"],
            "encoder_capacity": row["encoder_capacity"],
            "decoder_capacity": row["decoder_capacity"],
            "insertion_policy": row["insertion_policy"],
            "blocked_message_count": row["blocked_message_count"],
            "blocked_field_count": row["blocked_field_count"],
            "insertion_pressure_count": row["insertion_pressure_count"],
            "capacity_shortage_count": row["capacity_shortage_count"],
            "dynamic_reference_count": row["dynamic_reference_count"],
            "decoder_eviction_count": row["decoder_eviction_count"],
            "is_baseline": row["is_baseline"],
            "blocked_message_delta_vs_baseline": row[
                "blocked_message_delta_vs_baseline"
            ],
            "capacity_delta_bytes": row["capacity_delta_bytes"],
        }
        for row in comparison["rows"]
    ]
