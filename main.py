#!/usr/bin/env python3
"""Run deterministic Clock/LRU-K simulations and write a tuning report."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from water_trace.analysis import (
    compare_partitioning,
    dedupe_sensitivity,
    derive_partition_plan,
    diagnose_pollution,
    evaluate_prefetch,
    prefetch_error_sensitivity,
)
from water_trace.reporting import (
    sha256_file,
    summarize_run,
    write_canonical_schedule,
    write_json,
    write_mapping_ledger,
    write_markdown,
    write_run_artifacts,
)
from water_trace.simulator import run_partitioned, run_unpartitioned
from water_trace.trace_io import (
    load_page_map,
    load_trace,
    load_workloads,
    validate_trace_against_workloads,
)


ROOT = Path(__file__).resolve().parent


def _load_config(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("pool config must be a JSON object")
    required = (
        "pool_capacity_pages",
        "initial_pages",
        "clock_hand_start",
        "lru_k",
        "strategies",
        "latency_model_ms",
    )
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError(f"pool config missing fields: {', '.join(missing)}")
    if payload["pool_capacity_pages"] < 1:
        raise ValueError("pool_capacity_pages must be >= 1")
    if not isinstance(payload["initial_pages"], list):
        raise ValueError("initial_pages must be a list")
    if len(set(payload["initial_pages"])) != len(payload["initial_pages"]):
        raise ValueError("initial_pages contains duplicates")
    if not payload["strategies"]:
        raise ValueError("at least one strategy is required")
    return payload


def _run_one(
    events,
    page_map,
    *,
    strategy: str,
    capacity: int,
    plan: dict[str, int],
    initial_pages: list[int],
    prefetch_enabled: bool,
    latency_model: dict[str, float],
    unused_prefetch_pages: set[int],
    mode: str,
    clock_hand_start: int,
    lru_k: int,
) -> dict[str, Any]:
    if mode == "unpartitioned":
        return run_unpartitioned(
            events,
            page_map,
            strategy=strategy,
            capacity=capacity,
            initial_pages=initial_pages,
            prefetch_enabled=prefetch_enabled,
            latency_model=latency_model,
            unused_prefetch_pages=unused_prefetch_pages,
            clock_hand_start=clock_hand_start,
            lru_k=lru_k,
        )
    return run_partitioned(
        events,
        page_map,
        strategy=strategy,
        plan=plan,
        initial_pages=initial_pages,
        prefetch_enabled=prefetch_enabled,
        latency_model=latency_model,
        unused_prefetch_pages=unused_prefetch_pages,
        clock_hand_start=clock_hand_start,
        lru_k=lru_k,
    )


def _artifact_round_trip(result: dict[str, Any], artifact_dir: Path, run_name: str) -> dict[str, Any]:
    return write_run_artifacts(result, artifact_dir, run_name)


def _run_report(args: argparse.Namespace) -> dict[str, Any]:
    data_dir = Path(args.data_dir)
    trace_path = Path(args.trace) if args.trace else data_dir / "access_trace.jsonl"
    page_map_path = Path(args.page_map) if args.page_map else data_dir / "page_map.json"
    config_path = Path(args.config) if args.config else data_dir / "pool_config.json"
    workloads_path = Path(args.workloads) if args.workloads else data_dir / "workloads.json"
    output_path = Path(args.output)
    markdown_path = Path(args.markdown)
    artifact_dir = Path(args.artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)

    config = _load_config(config_path)
    page_map = load_page_map(page_map_path)
    workloads = load_workloads(workloads_path)
    bundle = load_trace(trace_path, page_map)
    validate_trace_against_workloads(bundle, workloads)

    capacity = int(config["pool_capacity_pages"])
    initial_pages = [int(page_no) for page_no in config["initial_pages"]]
    unknown_initial = set(initial_pages) - set(page_map)
    if unknown_initial:
        raise ValueError(f"initial_pages not present in page map: {sorted(unknown_initial)}")
    if len(initial_pages) > capacity:
        raise ValueError("initial_pages exceed pool capacity")

    latency_model = {
        key: float(config["latency_model_ms"][key])
        for key in (
            "hit_latency_ms",
            "table_miss_read_latency_ms",
            "index_miss_read_latency_ms",
        )
    }
    plan_detail = derive_partition_plan(
        bundle,
        page_map,
        capacity,
        cold_base_max=int(config.get("partition_policy", {}).get("cold_base_max", 8)),
        hot_headroom=int(config.get("partition_policy", {}).get("hot_headroom_pages", 2)),
    )
    plan = plan_detail["plan"]
    plan_path = artifact_dir / "partition_plan.json"
    write_json(plan_path, plan_detail)

    mapping_ledger_path = artifact_dir / "mapping_ledger.json"
    mapping_ref = write_mapping_ledger(bundle, mapping_ledger_path)
    canonical_path = artifact_dir / "canonical_schedule.jsonl"
    canonical_ref = write_canonical_schedule(bundle, canonical_path)

    hot_set = bundle.hot_set
    if not hot_set:
        raise ValueError("page map has no alarm-hot pages")
    hot_page_rows = [
        {
            **page_map[page_no].to_dict(),
            "trace_accesses": sum(
                1 for event in bundle.canonical_events if event.page_no == page_no
            ),
        }
        for page_no in sorted(hot_set)
    ]

    strategies = list(config["strategies"])
    strategy_sections: dict[str, Any] = {}
    candidates: list[dict[str, Any]] = []
    all_run_summaries: dict[str, Any] = {}

    for strategy in strategies:
        runs: dict[str, dict[str, Any]] = {}
        run_summaries: dict[str, dict[str, Any]] = {}

        def execute(
            key: str,
            events,
            *,
            mode: str,
            prefetch_enabled: bool,
            artifact_prefix: str,
        ) -> dict[str, Any]:
            result = _run_one(
                events,
                page_map,
                strategy=strategy,
                capacity=capacity,
                plan=plan,
                initial_pages=initial_pages,
                prefetch_enabled=prefetch_enabled,
                latency_model=latency_model,
                unused_prefetch_pages=bundle.unused_prefetch_pages,
                mode=mode,
                clock_hand_start=int(config["clock_hand_start"]),
                lru_k=int(config["lru_k"]),
            )
            runs[key] = result
            artifacts = _artifact_round_trip(result, artifact_dir, artifact_prefix)
            run_summaries[key] = summarize_run(result, artifacts)
            return result

        unpartitioned_off = execute(
            "unpartitioned_prefetch_off",
            bundle.canonical_events,
            mode="unpartitioned",
            prefetch_enabled=False,
            artifact_prefix=f"{strategy}_unpartitioned_prefetch_off",
        )
        unpartitioned_on = execute(
            "unpartitioned_prefetch_on",
            bundle.canonical_events,
            mode="unpartitioned",
            prefetch_enabled=True,
            artifact_prefix=f"{strategy}_unpartitioned_prefetch_on",
        )
        partitioned_off = execute(
            "partitioned_prefetch_off",
            bundle.canonical_events,
            mode="partitioned",
            prefetch_enabled=False,
            artifact_prefix=f"{strategy}_partitioned_prefetch_off",
        )
        partitioned_on = execute(
            "partitioned_prefetch_on",
            bundle.canonical_events,
            mode="partitioned",
            prefetch_enabled=True,
            artifact_prefix=f"{strategy}_partitioned_prefetch_on",
        )
        raw_off = execute(
            "raw_unpartitioned_prefetch_off",
            bundle.raw_events,
            mode="unpartitioned",
            prefetch_enabled=False,
            artifact_prefix=f"{strategy}_raw_unpartitioned_prefetch_off",
        )

        pollution_off = diagnose_pollution(
            unpartitioned_off, bundle.canonical_events, page_map, hot_set
        )
        pollution_on = diagnose_pollution(
            unpartitioned_on, bundle.canonical_events, page_map, hot_set
        )
        partition_comparison_off = compare_partitioning(
            unpartitioned_off, partitioned_off, bundle.canonical_events, hot_set
        )
        partition_comparison_on = compare_partitioning(
            unpartitioned_on, partitioned_on, bundle.canonical_events, hot_set
        )
        prefetch_evaluation = evaluate_prefetch(
            partitioned_off,
            partitioned_on,
            bundle,
            hot_set,
            capacity,
            config.get("prefetch_evaluation_thresholds"),
            workloads.get("prefetch_policy"),
        )
        dedupe = dedupe_sensitivity(raw_off, unpartitioned_off, bundle)
        prefetch_sensitivity = prefetch_error_sensitivity(
            unpartitioned_on, bundle.canonical_events, bundle, hot_set
        )

        strategy_sections[strategy] = {
            "unpartitioned": {
                "prefetch_off": run_summaries["unpartitioned_prefetch_off"],
                "prefetch_on": run_summaries["unpartitioned_prefetch_on"],
            },
            "partitioned": {
                "prefetch_off": run_summaries["partitioned_prefetch_off"],
                "prefetch_on": run_summaries["partitioned_prefetch_on"],
            },
            "raw_unpartitioned_prefetch_off": run_summaries[
                "raw_unpartitioned_prefetch_off"
            ],
            "pollution": {
                "prefetch_off": pollution_off,
                "prefetch_on": pollution_on,
            },
            "partition_comparison": {
                "prefetch_off": partition_comparison_off,
                "prefetch_on": partition_comparison_on,
            },
            "prefetch_evaluation": prefetch_evaluation,
            "dedupe_sensitivity": dedupe,
            "prefetch_error_sensitivity": prefetch_sensitivity,
        }
        all_run_summaries.update(
            {f"{strategy}/{key}": value for key, value in run_summaries.items()}
        )

        selected_prefetch_key = (
            "prefetch_on"
            if prefetch_evaluation["policy"]["enabled_recommendation"]
            else "prefetch_off"
        )
        selected_comparison = strategy_sections[strategy]["partition_comparison"][
            selected_prefetch_key
        ]
        selected_run = strategy_sections[strategy]["partitioned"][selected_prefetch_key]
        tail = selected_comparison["alarm_tail_latency"]["after"]
        probe = selected_comparison["after_partitioned"]
        candidates.append(
            {
                "strategy": strategy,
                "prefetch_key": selected_prefetch_key,
                "prefetch_enabled": selected_prefetch_key == "prefetch_on",
                "alarm_probe_hit_rate": probe["hot_probe_hit_rate"],
                "alarm_tail_p95_ms": tail["p95_latency_ms"],
                "demand_hit_rate": selected_run["metrics"]["demand_hit_rate"],
                "physical_reads": selected_run["metrics"]["physical_reads"],
                "comparison": selected_comparison,
                "run": selected_run,
                "evaluation": prefetch_evaluation,
            }
        )

    candidates.sort(
        key=lambda item: (
            -(item["alarm_probe_hit_rate"] or 0.0),
            item["alarm_tail_p95_ms"] if item["alarm_tail_p95_ms"] is not None else float("inf"),
            -(item["demand_hit_rate"] or 0.0),
            item["physical_reads"],
            item["strategy"],
        )
    )
    selected = candidates[0]
    selected_comparison = selected["comparison"]
    selected_run = selected["run"]
    before_probe = selected_comparison["before_unpartitioned"]["hot_probe_hit_rate"]
    after_probe = selected_comparison["after_partitioned"]["hot_probe_hit_rate"]
    before_tail = selected_comparison["alarm_tail_latency"]["before"]
    after_tail = selected_comparison["alarm_tail_latency"]["after"]
    recommendation = {
        "strategy": selected["strategy"],
        "prefetch_enabled": selected["prefetch_enabled"],
        "prefetch_setting": selected["prefetch_key"],
        "partition_plan": plan,
        "alarm_probe_hit_rate_before": before_probe,
        "alarm_probe_hit_rate_after": after_probe,
        "alarm_probe_hit_rate_improvement": selected_comparison["delta"][
            "hot_probe_hit_rate_delta"
        ],
        "alarm_probe_misses_avoided": selected_comparison["delta"][
            "hot_probe_misses_avoided"
        ],
        "alarm_tail_p95_before_ms": before_tail["p95_latency_ms"],
        "alarm_tail_p95_after_ms": after_tail["p95_latency_ms"],
        "alarm_tail_p95_improvement_ms": selected_comparison["alarm_tail_latency"][
            "p95_improvement_ms"
        ],
        "alarm_tail_p95_improvement_pct": selected_comparison["alarm_tail_latency"][
            "p95_improvement_pct"
        ],
        "demand_hit_rate": selected_run["metrics"]["demand_hit_rate"],
        "demand_misses": selected_run["metrics"]["demand_misses"],
        "physical_reads": selected_run["metrics"]["physical_reads"],
        "prefetch_judgement": selected["evaluation"]["policy"]["judgement"],
        "ranking_key": (
            "highest scan-period alarm-hot probe hit rate, then lowest alarm-tail p95, "
            "then highest overall demand hit rate, then fewest physical reads"
        ),
        "rationale": (
            "Partitioning isolates alarm table/index pages from history scan evictions. "
            "The prefetch decision uses only trace-observable demand-miss reduction, unused "
            "peak pool occupancy, and physical-read growth thresholds."
        ),
        "verified_partition_improvement": bool(
            before_probe is not None
            and after_probe is not None
            and after_probe > before_probe
        ),
    }

    trace_summary = {
        "raw_record_count": len(bundle.raw_events),
        "canonical_event_count": len(bundle.canonical_events),
        "canonical_demand_event_count": sum(
            1 for event in bundle.canonical_events if event.event_kind == "demand"
        ),
        "canonical_prefetch_event_count": len(bundle.prefetch_audit_items),
        "duplicate_group_count": len(bundle.duplicate_groups),
        "merged_duplicate_record_count": sum(
            len(group["dropped"]) for group in bundle.duplicate_groups
        ),
        "unused_prefetch_pages": sorted(bundle.unused_prefetch_pages),
        "useful_prefetch_pages": sorted(bundle.useful_prefetch_pages),
    }
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "generator": "water_trace/main.py",
        "inputs": {
            "trace": {"path": str(trace_path), "sha256": sha256_file(trace_path)},
            "page_map": {
                "path": str(page_map_path),
                "sha256": sha256_file(page_map_path),
            },
            "config": {"path": str(config_path), "sha256": sha256_file(config_path)},
            "workloads": {
                "path": str(workloads_path),
                "sha256": sha256_file(workloads_path),
            },
        },
        "config": config,
        "workloads": workloads,
        "fairness": {
            "canonical_trace_sha256": bundle.source_sha256,
            "shared_initial_pages": initial_pages,
            "shared_initial_page_set": sorted(initial_pages),
            "clock_initial_reference_bits": [0 for _ in initial_pages],
            "lru_k_initial_history": {
                str(page_no): [0] for page_no in sorted(initial_pages)
            },
            "statement": (
                "Every Clock and LRU-K run consumes the same canonical event schedule "
                "and the same initial resident page set. Policy metadata is initialized "
                "by each policy's own deterministic rule."
            ),
        },
        "trace_summary": trace_summary,
        "alarm_hot_set": hot_page_rows,
        "mapping_ledger": mapping_ref,
        "canonical_schedule": canonical_ref,
        "partition_plan": plan_detail,
        "partition_plan_artifact": {
            "path": str(plan_path),
            "sha256": sha256_file(plan_path),
        },
        "strategies": strategy_sections,
        "recommendation": recommendation,
        "candidate_ranking": [
            {
                "strategy": row["strategy"],
                "prefetch_setting": row["prefetch_key"],
                "alarm_probe_hit_rate": row["alarm_probe_hit_rate"],
                "alarm_tail_p95_ms": row["alarm_tail_p95_ms"],
                "demand_hit_rate": row["demand_hit_rate"],
                "physical_reads": row["physical_reads"],
            }
            for row in candidates
        ],
        "accounting": {
            "all_runs": all_run_summaries,
            "formulas": {
                "demand_hit_rate": "demand_hits / demand_accesses",
                "physical_reads": "demand_misses + prefetch_fills",
                "hot_pollution_ratio": (
                    "distinct hot pages evicted during history_scan / alarm hot set size"
                ),
                "query_latency_ms": (
                    "hits * hit_latency_ms + table_misses * "
                    "table_miss_read_latency_ms + index_misses * "
                    "index_miss_read_latency_ms"
                ),
                "tail_p95": "nearest-rank 95th percentile of alarm_tail query latencies",
                "partition_capacity": "sum(partition capacities) = pool capacity",
            },
            "configuration_numbers": {
                "pool_capacity": capacity,
                "initial_pages": initial_pages,
                "clock_hand_start": int(config["clock_hand_start"]),
                "lru_k": int(config["lru_k"]),
                "latency_model_ms": latency_model,
            },
        },
    }
    write_json(output_path, report)
    write_markdown(markdown_path, report)
    return report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        default=str(ROOT / "data"),
        help="directory containing default sample inputs",
    )
    parser.add_argument("--trace", help="override access trace path")
    parser.add_argument("--page-map", help="override page map path")
    parser.add_argument("--config", help="override pool config path")
    parser.add_argument("--workloads", help="override workload descriptions path")
    parser.add_argument(
        "--output",
        default=str(ROOT / "reports" / "tuning_report.json"),
        help="structured JSON report path",
    )
    parser.add_argument(
        "--markdown",
        default=str(ROOT / "reports" / "tuning_report.md"),
        help="human-readable Markdown report path",
    )
    parser.add_argument(
        "--artifact-dir",
        default=str(ROOT / "reports" / "artifacts"),
        help="directory for trace ledgers, operation logs, and eviction logs",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    report = _run_report(args)
    recommendation = report["recommendation"]
    print(
        "report written: "
        f"{Path(args.output).resolve()} and {Path(args.markdown).resolve()}"
    )
    print(
        "recommendation: "
        f"strategy={recommendation['strategy']}, "
        f"prefetch={'on' if recommendation['prefetch_enabled'] else 'off'}, "
        f"alarm-probe-hit-rate="
        f"{recommendation['alarm_probe_hit_rate_before']}->"
        f"{recommendation['alarm_probe_hit_rate_after']}, "
        f"alarm-tail-p95-ms="
        f"{recommendation['alarm_tail_p95_before_ms']}->"
        f"{recommendation['alarm_tail_p95_after_ms']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

