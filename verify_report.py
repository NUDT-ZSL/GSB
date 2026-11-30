#!/usr/bin/env python3
"""Independently replay reported runs and verify eviction/hit/accounting data."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


class RefClock:
    def __init__(self, capacity: int, initial: list[int], hand_start: int = 0) -> None:
        self.capacity = capacity
        self.frames: list[int | None] = list(initial) + [None] * (capacity - len(initial))
        self.refs = [0] * capacity
        self.hand = hand_start % capacity
        self.resident = set(initial)
        self.slot_for = {
            page_no: slot for slot, page_no in enumerate(self.frames) if page_no is not None
        }

    def _free_slot(self) -> int | None:
        for offset in range(self.capacity):
            slot = (self.hand + offset) % self.capacity
            if self.frames[slot] is None:
                return slot
        return None

    def _victim(self) -> int:
        for _ in range(2 * self.capacity):
            if self.refs[self.hand] == 0:
                return self.hand
            self.refs[self.hand] = 0
            self.hand = (self.hand + 1) % self.capacity
        raise AssertionError("reference Clock replay could not find a victim")

    def _insert(self, page_no: int) -> int | None:
        slot = self._free_slot()
        evicted = None
        if slot is None:
            slot = self._victim()
            evicted = self.frames[slot]
            assert evicted is not None
            self.resident.remove(evicted)
            del self.slot_for[evicted]
        self.frames[slot] = page_no
        self.refs[slot] = 1
        self.hand = (slot + 1) % self.capacity
        self.resident.add(page_no)
        self.slot_for[page_no] = slot
        return evicted

    def demand(self, page_no: int) -> tuple[str, int | None]:
        if page_no in self.resident:
            self.refs[self.slot_for[page_no]] = 1
            return "hit", None
        return "miss", self._insert(page_no)

    def prefetch(self, page_no: int) -> tuple[str, int | None]:
        if page_no in self.resident:
            return "prefetch_hit", None
        return "prefetch_fill", self._insert(page_no)


class RefLRUK:
    def __init__(
        self, capacity: int, initial: list[int], k: int = 2
    ) -> None:
        self.capacity = capacity
        self.k = k
        self.resident = set(initial)
        self.history: dict[int, list[int]] = {page: [0] for page in initial}

    def _touch(self, page_no: int, seq: int) -> None:
        history = self.history.setdefault(page_no, [])
        history.append(seq)
        if len(history) > self.k:
            history.pop(0)

    def _insert(self, page_no: int, seq: int) -> int | None:
        evicted = None
        if len(self.resident) >= self.capacity:
            def key(candidate: int) -> tuple[int, int, int, int]:
                history = self.history.get(candidate, [])
                last = history[-1] if history else 0
                if len(history) < self.k:
                    return (0, len(history), last, candidate)
                return (1, history[-self.k], last, candidate)

            evicted = min(self.resident, key=key)
            self.resident.remove(evicted)
            self.history.pop(evicted, None)
        self.resident.add(page_no)
        self.history[page_no] = [seq]
        return evicted

    def demand(self, page_no: int, seq: int) -> tuple[str, int | None]:
        if page_no in self.resident:
            self._touch(page_no, seq)
            return "hit", None
        return "miss", self._insert(page_no, seq)

    def prefetch(self, page_no: int, seq: int) -> tuple[str, int | None]:
        if page_no in self.resident:
            return "prefetch_hit", None
        return "prefetch_fill", self._insert(page_no, seq)


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return round(ordered[rank - 1], 6)


def build_caches(
    strategy: str,
    capacity: int,
    plan: dict[str, int] | None,
    initial_pages: list[int],
    events: list[dict[str, Any]],
    clock_hand_start: int,
    lru_k: int,
) -> dict[str, Any]:
    if plan is None:
        if strategy == "clock":
            return {"": RefClock(capacity, initial_pages, clock_hand_start)}
        return {"": RefLRUK(capacity, initial_pages, lru_k)}

    by_partition: dict[str, list[int]] = {key: [] for key in plan}
    for page_no in initial_pages:
        matching = None
        for event in events:
            if event["page_no"] == page_no:
                matching = f"{event['table']}|{event['page_type']}"
                break
        if matching is None:
            raise AssertionError(f"cannot locate initial page {page_no} in trace")
        by_partition[matching].append(page_no)

    caches: dict[str, Any] = {}
    for part_id, part_capacity in sorted(plan.items()):
        initial = by_partition.get(part_id, [])
        if strategy == "clock":
            cache: Any = RefClock(part_capacity, initial, clock_hand_start)
        else:
            cache = RefLRUK(part_capacity, initial, lru_k)
        caches[part_id] = cache
    return caches


def replay(
    events: list[dict[str, Any]],
    strategy: str,
    capacity: int,
    plan: dict[str, int] | None,
    initial_pages: list[int],
    prefetch_enabled: bool,
    clock_hand_start: int,
    lru_k: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    caches = build_caches(
        strategy,
        capacity,
        plan,
        initial_pages,
        events,
        clock_hand_start,
        lru_k,
    )
    expected_ops: list[dict[str, Any]] = []
    evictions: list[dict[str, Any]] = []
    for event in events:
        part_id = "" if plan is None else f"{event['table']}|{event['page_type']}"
        cache = caches[part_id]
        if event["event_kind"] == "demand":
            if strategy == "clock":
                outcome, evicted = cache.demand(event["page_no"])
            else:
                outcome, evicted = cache.demand(event["page_no"], event["access_seq"])
        elif prefetch_enabled:
            if strategy == "clock":
                outcome, evicted = cache.prefetch(event["page_no"])
            else:
                outcome, evicted = cache.prefetch(event["page_no"], event["access_seq"])
        else:
            outcome, evicted = "prefetch_disabled", None
        expected_ops.append(
            {
                "record_id": event["record_id"],
                "access_seq": event["access_seq"],
                "event_kind": event["event_kind"],
                "outcome": outcome,
                "evicted_page_no": evicted,
            }
        )
        if evicted is not None:
            evictions.append(
                {
                    "record_id": event["record_id"],
                    "access_seq": event["access_seq"],
                    "evicted_page_no": evicted,
                    "workload": event["workload"],
                    "phase": event["phase"],
                }
            )
    return expected_ops, evictions


def compare_operations(
    expected: list[dict[str, Any]],
    logged: list[dict[str, Any]],
    run_name: str,
) -> list[str]:
    errors: list[str] = []
    if len(expected) != len(logged):
        return [f"{run_name}: operation count {len(logged)} != expected {len(expected)}"]
    for position, (want, got) in enumerate(zip(expected, logged, strict=True), start=1):
        if got.get("record_id") != want["record_id"]:
            errors.append(f"{run_name}: op {position} record_id mismatch")
            break
        if got.get("outcome") != want["outcome"]:
            errors.append(
                f"{run_name}: op {position} {want['record_id']} outcome "
                f"{got.get('outcome')!r} != {want['outcome']!r}"
            )
            break
        if got.get("evicted_page_no") != want["evicted_page_no"]:
            errors.append(
                f"{run_name}: op {position} {want['record_id']} eviction "
                f"{got.get('evicted_page_no')!r} != {want['evicted_page_no']!r}"
            )
            break
    return errors


def count_metrics(operations: list[dict[str, Any]]) -> dict[str, int]:
    demand = [op for op in operations if op["event_kind"] == "demand"]
    prefetch = [op for op in operations if op["event_kind"] == "prefetch"]
    hits = sum(op["outcome"] == "hit" for op in demand)
    misses = sum(op["outcome"] == "miss" for op in demand)
    prefetch_fills = sum(op["outcome"] == "prefetch_fill" for op in prefetch)
    return {
        "demand_accesses": len(demand),
        "demand_hits": hits,
        "demand_misses": misses,
        "prefetch_hits": sum(op["outcome"] == "prefetch_hit" for op in prefetch),
        "prefetch_fills": prefetch_fills,
        "physical_reads": misses + prefetch_fills,
        "eviction_count": sum(op["evicted_page_no"] is not None for op in operations),
    }


def pollution_from_evictions(
    evictions: list[dict[str, Any]],
    events: list[dict[str, Any]],
    hot_set: set[int],
) -> dict[str, Any]:
    scan_events = [event for event in events if event["workload"] == "history_scan"]
    start = min(event["access_seq"] for event in scan_events)
    end = max(event["access_seq"] for event in scan_events)
    within = [ev for ev in evictions if start <= ev["access_seq"] <= end]
    hot = [ev for ev in within if ev["evicted_page_no"] in hot_set]
    first = min((ev["access_seq"] for ev in hot), default=None)
    distinct = {ev["evicted_page_no"] for ev in hot}
    return {
        "start": start,
        "end": end,
        "first_hot": first,
        "scan_eviction_count": len(within),
        "hot_pages_evicted_count": len(distinct),
        "hot_pages": sorted(distinct),
        "ratio": len(distinct) / len(hot_set) if hot_set else None,
    }


def query_latencies(
    operations: list[dict[str, Any]], latency_model: dict[str, float]
) -> dict[tuple[str, str, str], float]:
    values: dict[tuple[str, str, str], float] = {}
    for op in operations:
        if op["event_kind"] != "demand":
            continue
        key = (op["phase"], op["workload"], op["query_id"])
        values.setdefault(key, 0.0)
        if op["outcome"] == "hit":
            values[key] += latency_model["hit_latency_ms"]
        elif op["page_type"] == "table":
            values[key] += latency_model["table_miss_read_latency_ms"]
        else:
            values[key] += latency_model["index_miss_read_latency_ms"]
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report",
        default=str(Path(__file__).resolve().parent / "reports" / "tuning_report.json"),
    )
    parser.add_argument(
        "--output",
        default=str(
            Path(__file__).resolve().parent / "reports" / "verification_report.json"
        ),
    )
    args = parser.parse_args()

    with Path(args.report).open("r", encoding="utf-8") as handle:
        report = json.load(handle)
    schedule = load_jsonl(report["canonical_schedule"]["path"])
    with Path(report["mapping_ledger"]["path"]).open("r", encoding="utf-8") as handle:
        mapping_ledger = json.load(handle)
    raw_schedule = mapping_ledger["raw_records"]
    hot_set = {row["page_no"] for row in report["alarm_hot_set"]}
    config_values = report["accounting"]["configuration_numbers"]
    initial_pages = list(config_values["initial_pages"])
    clock_hand_start = int(config_values["clock_hand_start"])
    lru_k = int(config_values["lru_k"])
    latency_model = config_values["latency_model_ms"]
    plan = report["partition_plan"]["plan"]

    checks: list[dict[str, Any]] = []
    errors: list[str] = []

    def check(name: str, condition: bool, detail: Any) -> None:
        checks.append({"name": name, "ok": bool(condition), "detail": detail})
        if not condition:
            errors.append(f"{name}: {detail}")

    check(
        "partition capacity sum",
        sum(plan.values()) == config_values["pool_capacity"],
        {"sum": sum(plan.values()), "capacity": config_values["pool_capacity"]},
    )
    observed_initial_states = {
        tuple(run["metrics"]["initial_resident_pages"])
        for strategy in report["strategies"].values()
        for mode_key in ("unpartitioned", "partitioned")
        for run in strategy[mode_key].values()
    }
    check(
        "Clock and LRU-K shared initial pool",
        observed_initial_states == {tuple(sorted(initial_pages))},
        {
            "observed": sorted(observed_initial_states),
            "expected": [tuple(sorted(initial_pages))],
        },
    )
    for row in report["partition_plan"]["partitions"]:
        if row["hot_page_count"]:
            check(
                f"hot partition protection {row['partition_id']}",
                row["allocated_capacity"] >= row["hot_page_count"],
                {
                    "allocated": row["allocated_capacity"],
                    "hot_page_count": row["hot_page_count"],
                },
            )

    run_matrices: dict[str, dict[str, Any]] = {}
    for strategy, section in report["strategies"].items():
        matrix: dict[str, Any] = {}
        for mode_key, mode in (("unpartitioned", "unpartitioned"), ("partitioned", "partitioned")):
            for prefetch_key, enabled in (
                ("prefetch_off", False),
                ("prefetch_on", True),
            ):
                run = section[mode_key][prefetch_key]
                logged = load_jsonl(run["artifacts"]["operations"])
                expected_ops, expected_evictions = replay(
                    schedule,
                    strategy,
                    config_values["pool_capacity"] if mode == "unpartitioned" else sum(plan.values()),
                    None if mode == "unpartitioned" else plan,
                    initial_pages,
                    enabled,
                    clock_hand_start,
                    lru_k,
                )
                run_name = f"{strategy}/{mode}/{prefetch_key}"
                cmp_errors = compare_operations(expected_ops, logged, run_name)
                for error in cmp_errors:
                    errors.append(error)
                check(
                    f"{run_name} operation/eviction replay",
                    not cmp_errors,
                    {"comparison": cmp_errors or "exact match"},
                )

                metrics = count_metrics(logged)
                reported = run["metrics"]
                for field in (
                    "demand_accesses",
                    "demand_hits",
                    "demand_misses",
                    "prefetch_hits",
                    "prefetch_fills",
                    "physical_reads",
                    "eviction_count",
                ):
                    check(
                        f"{run_name} metric {field}",
                        metrics[field] == reported[field],
                        {"replayed": metrics[field], "reported": reported[field]},
                    )

                pollution = pollution_from_evictions(expected_evictions, schedule, hot_set)
                matrix[mode_key + "_" + prefetch_key] = {
                    "operations": logged,
                    "evictions": expected_evictions,
                    "pollution": pollution,
                }
                if mode == "unpartitioned":
                    reported_pollution = section["pollution"][prefetch_key]
                    check(
                        f"{run_name} pollution boundary",
                        pollution["start"] == reported_pollution["scan_interval"]["phase_start_seq"]
                        and pollution["end"] == reported_pollution["scan_interval"]["phase_end_seq"],
                        {
                            "replayed": [pollution["start"], pollution["end"]],
                            "reported": [
                                reported_pollution["scan_interval"]["phase_start_seq"],
                                reported_pollution["scan_interval"]["phase_end_seq"],
                            ],
                        },
                    )
                    check(
                        f"{run_name} hot eviction set",
                        pollution["hot_pages"]
                        == [
                            row["page_no"]
                            for row in reported_pollution["hot_pages_evicted"]
                        ],
                        {
                            "replayed": pollution["hot_pages"],
                            "reported": [
                                row["page_no"]
                                for row in reported_pollution["hot_pages_evicted"]
                            ],
                        },
                    )
                    check(
                        f"{run_name} pollution ratio",
                        abs(
                            (pollution["ratio"] or 0.0)
                            - (reported_pollution["strict_hot_pollution_ratio"] or 0.0)
                        )
                        < 1e-12,
                        {
                            "replayed": pollution["ratio"],
                            "reported": reported_pollution[
                                "strict_hot_pollution_ratio"
                            ],
                        },
                    )

        for prefetch_key in ("prefetch_off", "prefetch_on"):
            before = matrix["unpartitioned_" + prefetch_key]
            after = matrix["partitioned_" + prefetch_key]
            probes = [
                event
                for event in schedule
                if event["workload"] == "alarm"
                and event["phase"] == "history_scan"
                and event["event_kind"] == "demand"
                and event["page_no"] in hot_set
            ]
            before_ops = {op["record_id"]: op for op in before["operations"]}
            after_ops = {op["record_id"]: op for op in after["operations"]}
            before_hits = sum(before_ops[e["record_id"]]["outcome"] == "hit" for e in probes)
            after_hits = sum(after_ops[e["record_id"]]["outcome"] == "hit" for e in probes)
            comparison = section["partition_comparison"][prefetch_key]
            check(
                f"{strategy}/{prefetch_key} partition probe replay",
                before_hits == comparison["before_unpartitioned"]["hot_probe_hits"]
                and after_hits == comparison["after_partitioned"]["hot_probe_hits"],
                {
                    "before_replayed": before_hits,
                    "after_replayed": after_hits,
                    "before_reported": comparison["before_unpartitioned"]["hot_probe_hits"],
                    "after_reported": comparison["after_partitioned"]["hot_probe_hits"],
                },
            )

            before_latency = query_latencies(before["operations"], latency_model)
            after_latency = query_latencies(after["operations"], latency_model)
            before_tail = [
                value for key, value in before_latency.items() if key[0] == "alarm_tail"
            ]
            after_tail = [
                value for key, value in after_latency.items() if key[0] == "alarm_tail"
            ]
            check(
                f"{strategy}/{prefetch_key} alarm tail p95",
                p95(before_tail) == comparison["alarm_tail_latency"]["before"]["p95_latency_ms"]
                and p95(after_tail) == comparison["alarm_tail_latency"]["after"]["p95_latency_ms"],
                {
                    "before_replayed": p95(before_tail),
                    "after_replayed": p95(after_tail),
                    "before_reported": comparison["alarm_tail_latency"]["before"][
                        "p95_latency_ms"
                    ],
                    "after_reported": comparison["alarm_tail_latency"]["after"][
                        "p95_latency_ms"
                    ],
                },
            )

        raw_run = section["raw_unpartitioned_prefetch_off"]
        raw_logged = load_jsonl(raw_run["artifacts"]["operations"])
        raw_expected_ops, raw_expected_evictions = replay(
            raw_schedule,
            strategy,
            config_values["pool_capacity"],
            None,
            initial_pages,
            False,
            clock_hand_start,
            lru_k,
        )
        raw_errors = compare_operations(
            raw_expected_ops, raw_logged, f"{strategy}/raw/unpartitioned"
        )
        for error in raw_errors:
            errors.append(error)
        check(
            f"{strategy} raw duplicate replay",
            not raw_errors,
            {"comparison": raw_errors or "exact match"},
        )
        raw_metrics = count_metrics(raw_logged)
        dedupe = section["dedupe_sensitivity"]
        raw_hit_rate = raw_metrics["demand_hits"] / raw_metrics["demand_accesses"]
        check(
            f"{strategy} raw duplicate hit-rate account",
            raw_hit_rate == dedupe["raw_hit_rate"]
            and raw_metrics["demand_accesses"] == dedupe["raw_demand_accesses"]
            and raw_metrics["demand_hits"] == dedupe["raw_demand_hits"],
            {
                "replayed_hit_rate": raw_hit_rate,
                "reported_hit_rate": dedupe["raw_hit_rate"],
                "replayed_accesses": raw_metrics["demand_accesses"],
                "reported_accesses": dedupe["raw_demand_accesses"],
            },
        )

        unused_pages = set(report["trace_summary"]["unused_prefetch_pages"])
        on_evictions = matrix["unpartitioned_prefetch_on"]["evictions"]
        scan_evictions = [
            eviction
            for eviction in on_evictions
            if eviction["workload"] == "history_scan"
        ]
        hot_evicted = {
            eviction["evicted_page_no"]
            for eviction in scan_evictions
            if eviction["evicted_page_no"] in hot_set
        }
        unused_evicted = {
            eviction["evicted_page_no"]
            for eviction in scan_evictions
            if eviction["evicted_page_no"] in unused_pages
        }
        strict_numerator = len(hot_evicted)
        strict_denominator = len(hot_set)
        inclusive_numerator = len(hot_evicted | unused_pages)
        inclusive_denominator = len(hot_set | unused_pages)
        sensitivity = section["prefetch_error_sensitivity"]
        check(
            f"{strategy} prefetch-error pollution account",
            sensitivity["strict_hot_pollution"]["numerator_pages"]
            == strict_numerator
            and sensitivity["strict_hot_pollution"]["denominator_pages"]
            == strict_denominator
            and sensitivity["prefetch_error_inclusive_pollution"]["numerator_pages"]
            == inclusive_numerator
            and sensitivity["prefetch_error_inclusive_pollution"]["denominator_pages"]
            == inclusive_denominator,
            {
                "replayed_strict": [strict_numerator, strict_denominator],
                "replayed_inclusive": [inclusive_numerator, inclusive_denominator],
                "reported_strict": [
                    sensitivity["strict_hot_pollution"]["numerator_pages"],
                    sensitivity["strict_hot_pollution"]["denominator_pages"],
                ],
                "reported_inclusive": [
                    sensitivity["prefetch_error_inclusive_pollution"]["numerator_pages"],
                    sensitivity["prefetch_error_inclusive_pollution"]["denominator_pages"],
                ],
            },
        )
        check(
            f"{strategy} unused-prefetch scan eviction account",
            sensitivity["unused_prefetch_pages_evicted_during_scan"]
            == sorted(unused_evicted),
            {
                "replayed": sorted(unused_evicted),
                "reported": sensitivity["unused_prefetch_pages_evicted_during_scan"],
            },
        )
        run_matrices[strategy] = matrix

        evaluation = section["prefetch_evaluation"]
        off = section["partitioned"]["prefetch_off"]["metrics"]
        on = section["partitioned"]["prefetch_on"]["metrics"]
        miss_change = (off["demand_misses"] - on["demand_misses"]) / off["demand_misses"]
        read_change = (on["physical_reads"] - off["physical_reads"]) / off["physical_reads"]
        expected_enable = (
            miss_change >= evaluation["policy"]["thresholds"]["min_demand_miss_reduction_pct"]
            and evaluation["policy"]["unused_prefetch_peak_capacity_pct"]
            <= evaluation["policy"]["thresholds"]["max_unused_peak_capacity_pct"]
            and read_change <= evaluation["policy"]["thresholds"]["max_net_io_increase_pct"]
        )
        check(
            f"{strategy} prefetch policy replay",
            expected_enable == evaluation["policy"]["enabled_recommendation"],
            {
                "replayed": expected_enable,
                "reported": evaluation["policy"]["enabled_recommendation"],
            },
        )
        check(
            f"{strategy} prefetch miss/read accounting",
            miss_change == evaluation["demand_miss_reduction_pct"]
            and read_change == evaluation["physical_read_increase_pct"],
            {
                "miss_change_replayed": miss_change,
                "miss_change_reported": evaluation["demand_miss_reduction_pct"],
                "read_change_replayed": read_change,
                "read_change_reported": evaluation["physical_read_increase_pct"],
            },
        )

    recommendation = report["recommendation"]
    check(
        "recommendation partition capacity",
        sum(recommendation["partition_plan"].values()) == config_values["pool_capacity"],
        {
            "sum": sum(recommendation["partition_plan"].values()),
            "capacity": config_values["pool_capacity"],
        },
    )
    check(
        "recommendation verified improvement",
        recommendation["verified_partition_improvement"],
        {
            "before": recommendation["alarm_probe_hit_rate_before"],
            "after": recommendation["alarm_probe_hit_rate_after"],
        },
    )

    summary = {
        "ok": not errors,
        "check_count": len(checks),
        "failed_check_count": len(errors),
        "errors": errors,
        "checks": checks,
        "method": (
            "A separate reference replayer reconstructs Clock and LRU-K state from "
            "the canonical schedule, initial page list, partition capacities, and "
            "prefetch switch. It compares every operation outcome and eviction, then "
            "recomputes hit/miss/read/pollution/p95 values."
        ),
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        f"verification: {'PASS' if summary['ok'] else 'FAIL'} "
        f"({summary['check_count']} checks, {summary['failed_check_count']} failed)"
    )
    if errors:
        for error in errors[:20]:
            print(f"- {error}")
    print(f"verification report: {output.resolve()}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

