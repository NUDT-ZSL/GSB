from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import SNAPSHOT_FORMAT_VERSION
from .accounts import build_accounts, build_request_account_rows
from .cache import EdgeCache, CacheEntry
from .dataset import Dataset, load_dataset, validate_dataset, failure_report
from .io_utils import canonical_fingerprint, read_json, write_json, write_jsonl
from .link import LinkTable
from .scoring import ShardView, build_shard_views, rank_score_rows, score_shards, WindowLedger
from .snapshot import build_snapshot_diff


DECISIONS_FILE = "request_decisions.jsonl"
ACCOUNT_ROWS_FILE = "request_accounts.jsonl"
PREFETCH_FILE = "prefetch_events.jsonl"
WINDOW_EVENTS_FILE = "window_boundary_events.jsonl"
EVICTIONS_FILE = "evictions.jsonl"
EVICTION_SUMMARY_FILE = "eviction_summary.json"
ACCOUNTS_FILE = "accounts.json"
OWNERSHIP_FILE = "cache_ownership.json"
BUDGET_TABLE_FILE = "shard_budget_table.json"
BUDGET_CSV_FILE = "shard_budget.csv"
CAPACITY_BUDGET_FILE = "capacity_budget.json"
HEAT_RANKING_FILE = "heat_ranking.json"
PRIORITY_PLAN_FILE = "priority_plan.json"
VALIDATION_FILE = "validation_report.json"
SNAPSHOT_FILE = "cache_snapshot.json"
SNAPSHOT_DIFF_FILE = "snapshot_diff.json"
SNAPSHOT_HISTORY_FILE = "snapshot_history.json"
RUN_REPORT_FILE = "run_report.json"


@dataclass
class SimulationResult:
    dataset: Dataset
    validation: dict[str, Any]
    views: dict[str, ShardView]
    decisions: list[dict[str, Any]]
    account_rows: list[dict[str, Any]]
    accounts: dict[str, Any]
    evictions: list[dict[str, Any]]
    prefetch_rows: list[dict[str, Any]]
    window_events: list[dict[str, Any]]
    final_scores: dict[str, dict[str, Any]]
    rankings: list[dict[str, Any]]
    ownership: list[dict[str, Any]]
    capacity_budget: dict[str, Any]
    snapshot: dict[str, Any]


def _admit_with_eviction(
    cache: EdgeCache,
    view: ShardView,
    scores: dict[str, dict[str, Any]],
    seq: int,
    logical_time_ms: int,
    origin: str,
    trigger_shard_id: str,
    evictions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    while not cache.has_room(view.length_bytes):
        victim = cache.choose_victim(scores)
        victim_score = scores[victim.shard_id]
        used_before = cache.used_bytes
        cache.remove(victim.shard_id)
        order = len(evictions) + 1
        record = {
            "eviction_id": f"EV-{order:05d}",
            "eviction_order": order,
            "reason": "capacity_pressure_priority_lru",
            "trigger_request_seq": int(seq),
            "trigger_logical_time_ms": int(logical_time_ms),
            "trigger_shard_id": str(trigger_shard_id),
            "admission_shard_id": view.shard_id,
            "admission_origin": origin,
            "evicted_shard_id": victim.shard_id,
            "stele_id": victim.view.stele_id,
            "category": victim.view.category,
            "cache_key": victim.cache_key,
            "version": victim.version,
            "length_bytes": victim.length_bytes,
            "priority_tier": victim_score["priority_tier"],
            "tier_rank": victim_score["tier_rank"],
            "priority_score": victim_score["priority_score"],
            "lru_last_access_seq": victim.last_access_seq,
            "lru_last_access_logical_time_ms": victim.last_access_time_ms,
            "lru_access_order": victim.last_access_order,
            "used_bytes_before": used_before,
            "used_bytes_after": cache.used_bytes,
            "free_bytes_after": cache.capacity_bytes - cache.used_bytes,
            "resident_after_eviction": sorted(cache.entries),
        }
        evictions.append(record)
        records.append(record)
    cache.assert_budget_consistency()
    return records


def _source_fetch(
    seq: int,
    logical_time_ms: int,
    view: ShardView,
    link_table: LinkTable,
) -> tuple[dict[str, Any], float]:
    link_sample = link_table.asof(logical_time_ms)
    latency_ms = float(link_table.estimated_latency_ms(view.length_bytes, logical_time_ms))
    transfer_ms = max(0.0, latency_ms - float(link_sample["rtt_ms"]))
    fetch = {
        "initiated_at_ms": int(logical_time_ms),
        "request_seq": int(seq),
        "demand_shard_ids": [view.shard_id],
        "fetch_shard_ids": [view.shard_id],
        "link_sample": link_sample,
        "bandwidth_bps": link_sample["bandwidth_bps"],
        "rtt_ms": link_sample["rtt_ms"],
        "transfer_latency_ms": round(transfer_ms, 6),
        "estimated_latency_ms": round(latency_ms, 6),
        "accounted_latency_ms": round(latency_ms, 6),
    }
    return fetch, round(latency_ms, 6)


def simulate_dataset(
    dataset: Dataset,
    validation: dict[str, Any] | None = None,
) -> SimulationResult:
    if validation is None:
        validation = validate_dataset(dataset)
    config = dataset.config
    views = build_shard_views(dataset)
    link_table = LinkTable(dataset.links)
    ledger = WindowLedger(
        window_ms=int(config["window_ms"]),
        boundary=str(config["window_boundary"]),
    )
    cache = EdgeCache(int(config["cache_capacity_bytes"]))

    decisions: list[dict[str, Any]] = []
    evictions: list[dict[str, Any]] = []
    prefetch_rows: list[dict[str, Any]] = []
    window_events: list[dict[str, Any]] = []

    for index, request in enumerate(dataset.requests):
        seq = int(request.get("seq", index))
        logical_time_ms = int(request["logical_time_ms"])
        shard_id = str(request["shard_id"])
        view = views[shard_id]
        requested_cost = float(
            link_table.estimated_latency_ms(view.length_bytes, logical_time_ms)
        )
        existing_entry = cache.get(shard_id)
        is_hit = (
            existing_entry is not None
            and existing_entry.cache_key == view.cache_key
            and existing_entry.version == view.version
        )

        ledger.add(
            {
                "seq": seq,
                "logical_time_ms": logical_time_ms,
                "shard_id": shard_id,
                "estimated_cost_ms": round(requested_cost, 6),
                "is_miss": not is_hit,
            }
        )
        removed_events = ledger.prune(logical_time_ms)
        for removed in removed_events:
            window_events.append(
                {
                    "evaluation_request_seq": seq,
                    "evaluation_logical_time_ms": logical_time_ms,
                    "removal_reason": "sliding_window_boundary",
                    **removed,
                }
            )
        stats = ledger.aggregate()
        scores = score_shards(views, stats, link_table, logical_time_ms, config)

        request_evictions: list[dict[str, Any]] = []
        source_fetch: dict[str, Any] | None = None
        source_latency_ms: float | None = None
        source_bytes = 0
        hit_version: int | None = None
        hit_cache_key: str | None = None
        hit_origin: str | None = None
        admitted_to_cache = bool(is_hit)

        if is_hit and existing_entry is not None:
            cache.touch(existing_entry, seq, logical_time_ms)
            hit_version = existing_entry.version
            hit_cache_key = existing_entry.cache_key
            hit_origin = existing_entry.origin
        else:
            source_fetch, source_latency_ms = _source_fetch(
                seq, logical_time_ms, view, link_table
            )
            source_bytes = view.length_bytes
            if view.cacheable:
                request_evictions.extend(
                    _admit_with_eviction(
                        cache=cache,
                        view=view,
                        scores=scores,
                        seq=seq,
                        logical_time_ms=logical_time_ms,
                        origin="demand",
                        trigger_shard_id=shard_id,
                        evictions=evictions,
                    )
                )
                cache.add(view, seq, logical_time_ms, origin="demand")
                admitted_to_cache = True
            else:
                admitted_to_cache = False

        prefetch_config = config["prefetch"]
        selected_shards: list[str] = []
        prefetch_actions: list[dict[str, Any]] = []
        fetched_shards: list[str] = []
        admitted_shards: list[str] = []
        already_resident: list[str] = []
        skipped_non_cacheable: list[str] = []
        prefetch_latency_total = 0.0
        prefetch_bytes_total = 0

        if prefetch_config.get("enabled", True):
            lookahead = int(prefetch_config["lookahead_requests"])
            max_prefetch = int(prefetch_config["max_shards_per_request"])
            raw_candidates: list[str] = []
            candidate_request_seqs: list[int] = []
            for offset in range(1, lookahead + 1):
                next_index = index + offset
                if next_index >= len(dataset.requests):
                    break
                next_request = dataset.requests[next_index]
                candidate_id = str(next_request["shard_id"])
                candidate_view = views[candidate_id]
                if prefetch_config.get("same_stele_only", True) and candidate_view.stele_id != view.stele_id:
                    continue
                if candidate_id not in raw_candidates:
                    raw_candidates.append(candidate_id)
                    candidate_request_seqs.append(int(next_request.get("seq", next_index)))
            for candidate_id, candidate_seq in zip(raw_candidates, candidate_request_seqs):
                if len(selected_shards) >= max_prefetch:
                    break
                selected_shards.append(candidate_id)
                candidate_view = views[candidate_id]
                candidate_cost = float(
                    link_table.estimated_latency_ms(candidate_view.length_bytes, logical_time_ms)
                )
                action: dict[str, Any] = {
                    "prefetch_shard_id": candidate_id,
                    "candidate_request_seq": candidate_seq,
                    "cache_key": candidate_view.cache_key,
                    "version": candidate_view.version,
                    "length_bytes": candidate_view.length_bytes,
                    "status": "selected",
                    "source_latency_ms": round(candidate_cost, 6),
                }
                if not candidate_view.cacheable:
                    action["status"] = "skipped_non_cacheable"
                    skipped_non_cacheable.append(candidate_id)
                    prefetch_actions.append(action)
                    prefetch_rows.append(
                        {
                            "request_seq": seq,
                            "logical_time_ms": logical_time_ms,
                            "request_shard_id": shard_id,
                            "rule": "adjacent_request_same_stele",
                            **action,
                            "eviction_ids": [],
                        }
                    )
                    continue
                resident_entry = cache.get(candidate_id)
                if resident_entry is not None:
                    action["status"] = "already_resident"
                    already_resident.append(candidate_id)
                    prefetch_actions.append(action)
                    prefetch_rows.append(
                        {
                            "request_seq": seq,
                            "logical_time_ms": logical_time_ms,
                            "request_shard_id": shard_id,
                            "rule": "adjacent_request_same_stele",
                            **action,
                            "eviction_ids": [],
                        }
                    )
                    continue
                pf_evictions = _admit_with_eviction(
                    cache=cache,
                    view=candidate_view,
                    scores=scores,
                    seq=seq,
                    logical_time_ms=logical_time_ms,
                    origin="prefetch",
                    trigger_shard_id=shard_id,
                    evictions=evictions,
                )
                request_evictions.extend(pf_evictions)
                cache.add(candidate_view, seq, logical_time_ms, origin="prefetch")
                fetched_shards.append(candidate_id)
                admitted_shards.append(candidate_id)
                prefetch_latency_total += candidate_cost
                prefetch_bytes_total += candidate_view.length_bytes
                action["status"] = "admitted_prefetch"
                action["eviction_ids"] = [record["eviction_id"] for record in pf_evictions]
                prefetch_actions.append(action)
                prefetch_rows.append(
                    {
                        "request_seq": seq,
                        "logical_time_ms": logical_time_ms,
                        "request_shard_id": shard_id,
                        "rule": "adjacent_request_same_stele",
                        **action,
                    }
                )

        budget = cache.budget()
        cache.assert_budget_consistency()
        resident_after = sorted(cache.entries)
        decision = {
            "seq": seq,
            "request_index": index,
            "request_id": request.get("request_id"),
            "logical_time_ms": logical_time_ms,
            "shard_id": shard_id,
            "stele_id": view.stele_id,
            "category": view.category,
            "version": view.version,
            "cache_key": view.cache_key,
            "cacheable": view.cacheable,
            "admitted_to_cache": admitted_to_cache,
            "decision": "hit" if is_hit else "miss",
            "hit": bool(is_hit),
            "hit_version": hit_version,
            "hit_cache_key": hit_cache_key,
            "hit_origin": hit_origin,
            "hit_reason": (
                "prefetched_by_adjacent_rule"
                if is_hit and hit_origin == "prefetch"
                else "resident_from_prior_admission"
                if is_hit
                else None
            ),
            "source_fetch": source_fetch,
            "source_latency_ms": source_latency_ms,
            "source_bytes": source_bytes,
            "prefetch": {
                "enabled": bool(prefetch_config.get("enabled", True)),
                "rule": "adjacent_request_same_stele",
                "lookahead_requests": int(prefetch_config["lookahead_requests"]),
                "selected_shard_ids": selected_shards,
                "actions": prefetch_actions,
                "fetched_shard_ids": fetched_shards,
                "admitted_shard_ids": admitted_shards,
                "already_resident_shard_ids": already_resident,
                "skipped_non_cacheable_shard_ids": skipped_non_cacheable,
                "prefetch_source_bytes": prefetch_bytes_total,
                "prefetch_source_latency_ms": round(prefetch_latency_total, 6),
            },
            "prefetch_shards": selected_shards,
            "eviction_ids": [record["eviction_id"] for record in request_evictions],
            "evicted_shard_ids": [record["evicted_shard_id"] for record in request_evictions],
            "eviction_records": request_evictions,
            "cache_budget_after": budget,
            "resident_shard_ids_after": resident_after,
        }
        decisions.append(decision)

    final_time = int(dataset.requests[-1]["logical_time_ms"]) if dataset.requests else 0
    final_stats = ledger.aggregate()
    final_scores = score_shards(views, final_stats, link_table, final_time, config)
    rankings = rank_score_rows(final_scores)
    accounts = build_accounts(decisions, config)
    account_rows = build_request_account_rows(decisions)

    latest_eviction_by_shard: dict[str, dict[str, Any]] = {}
    for record in evictions:
        latest_eviction_by_shard[record["evicted_shard_id"]] = record

    ownership: list[dict[str, Any]] = []
    for shard_id in sorted(views):
        view = views[shard_id]
        score = final_scores[shard_id]
        entry = cache.get(shard_id)
        if entry is not None:
            ownership.append(
                {
                    "record_type": "cache_ownership",
                    "shard_id": shard_id,
                    "resident": True,
                    "node_id": config["node_id"],
                    "stele_id": view.stele_id,
                    "category": view.category,
                    "cache_key": entry.cache_key,
                    "version": entry.version,
                    "length_bytes": entry.length_bytes,
                    "cacheable": view.cacheable,
                    "admission_origin": entry.origin,
                    "resident_since_seq": entry.admitted_seq,
                    "resident_since_logical_time_ms": entry.admitted_time_ms,
                    "last_access_seq": entry.last_access_seq,
                    "last_access_logical_time_ms": entry.last_access_time_ms,
                    "last_access_order": entry.last_access_order,
                    "priority_tier": score["priority_tier"],
                    "priority_score": score["priority_score"],
                }
            )
        else:
            last_eviction = latest_eviction_by_shard.get(shard_id)
            ownership.append(
                {
                    "record_type": "cache_ownership",
                    "shard_id": shard_id,
                    "resident": False,
                    "node_id": config["node_id"],
                    "stele_id": view.stele_id,
                    "category": view.category,
                    "cache_key": view.cache_key,
                    "version": view.version,
                    "length_bytes": view.length_bytes,
                    "cacheable": view.cacheable,
                    "priority_tier": score["priority_tier"],
                    "priority_score": score["priority_score"],
                    "last_eviction_order": last_eviction["eviction_order"] if last_eviction else None,
                    "last_eviction_seq": last_eviction["trigger_request_seq"] if last_eviction else None,
                }
            )

    resident_ids = sorted(cache.entries)
    capacity_budget = {
        **cache.budget(),
        "catalog_shard_count": len(views),
        "catalog_total_bytes": sum(view.length_bytes for view in views.values()),
        "cacheable_shard_count": sum(1 for view in views.values() if view.cacheable),
        "cacheable_total_bytes": sum(
            view.length_bytes for view in views.values() if view.cacheable
        ),
        "resident_shard_ids": resident_ids,
        "note": "Shards are whole allocation units; free_bytes is the unreused capacity budget remainder.",
    }

    dataset_fingerprint = canonical_fingerprint(
        {
            "config": config,
            "manifest": dataset.manifest,
            "metadata": dataset.metadata,
            "requests": dataset.requests,
            "links": dataset.links,
        }
    )
    records: list[dict[str, Any]] = []
    for own_record in ownership:
        records.append(
            {
                "record_type": "cache_ownership",
                "record_id": f"ownership:{own_record['shard_id']}",
                "record": own_record,
            }
        )
    for decision in decisions:
        records.append(
            {
                "record_type": "request_decision",
                "record_id": f"request:{decision['seq']}",
                "record": decision,
            }
        )
    for record in evictions:
        records.append(
            {
                "record_type": "eviction",
                "record_id": (
                    f"eviction:{record['trigger_request_seq']}:"
                    f"{record['evicted_shard_id']}:{record['eviction_order']:05d}"
                ),
                "record": record,
            }
        )
    for group in accounts["by_stele_category"]:
        records.append(
            {
                "record_type": "hit_rate_group",
                "record_id": f"hit_rate_group:{group['stele_id']}:{group['category']}",
                "record": group,
            }
        )
    for group in accounts["by_category"]:
        records.append(
            {
                "record_type": "hit_rate_category",
                "record_id": f"hit_rate_category:{group['category']}",
                "record": group,
            }
        )
    for group in accounts["by_stele"]:
        records.append(
            {
                "record_type": "hit_rate_stele",
                "record_id": f"hit_rate_stele:{group['stele_id']}",
                "record": group,
            }
        )
    records.append(
        {
            "record_type": "account_summary",
            "record_id": "account_summary",
            "record": accounts["summary"],
        }
    )

    snapshot_base = {
        "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
        "dataset_fingerprint": dataset_fingerprint,
        "config_fingerprint": canonical_fingerprint(config),
        "node_id": config["node_id"],
        "logical_start_time_ms": int(dataset.requests[0]["logical_time_ms"]) if dataset.requests else 0,
        "logical_end_time_ms": final_time,
        "generator_component": "stele_cache.pipeline",
        "counts": {
            "shard_count": len(views),
            "request_count": len(decisions),
            "hit_count": accounts["summary"]["hit_count"],
            "miss_count": accounts["summary"]["miss_count"],
            "eviction_count": len(evictions),
            "resident_count": len(resident_ids),
            "prefetch_selected_count": accounts["summary"]["prefetch_selected_shard_count"],
        },
        "capacity_budget": capacity_budget,
        "ownership": ownership,
        "decisions": decisions,
        "evictions": evictions,
        "accounts": accounts,
        "records": records,
    }
    snapshot_revision = canonical_fingerprint(snapshot_base)[:16]
    snapshot = {"snapshot_revision": snapshot_revision, **snapshot_base}

    return SimulationResult(
        dataset=dataset,
        validation=validation,
        views=views,
        decisions=decisions,
        account_rows=account_rows,
        accounts=accounts,
        evictions=evictions,
        prefetch_rows=prefetch_rows,
        window_events=window_events,
        final_scores=final_scores,
        rankings=rankings,
        ownership=ownership,
        capacity_budget=capacity_budget,
        snapshot=snapshot,
    )


def _write_budget_table(result: SimulationResult, output_dir: Path) -> None:
    ownership_by_id = {row["shard_id"]: row for row in result.ownership}
    rows: list[dict[str, Any]] = []
    for rank, score in enumerate(result.rankings, start=1):
        shard_id = score["shard_id"]
        view = result.views[shard_id]
        own = ownership_by_id[shard_id]
        rows.append(
            {
                "rank": rank,
                "shard_id": shard_id,
                "stele_id": view.stele_id,
                "category": view.category,
                "shard_index": view.shard_index,
                "cache_key": view.cache_key,
                "version": view.version,
                "length_bytes": view.length_bytes,
                "digest": view.digest,
                "cacheable": view.cacheable,
                "cache_capacity_bytes": result.dataset.config["cache_capacity_bytes"],
                "priority_tier": score["priority_tier"],
                "priority_score": score["priority_score"],
                "window_access_count": score["window_access_count"],
                "source_cost_score_ms": score["source_cost_score_ms"],
                "resident_at_end": bool(own["resident"]),
                "allocated_bytes": view.length_bytes if own["resident"] else 0,
                "admission_origin": own.get("admission_origin"),
                "last_access_seq": own.get("last_access_seq"),
                "last_eviction_order": own.get("last_eviction_order"),
                "priority_basis": score["basis"],
            }
        )
    write_json(output_dir / BUDGET_TABLE_FILE, {"schema_version": 1, "rows": rows})
    fieldnames = [
        "rank",
        "shard_id",
        "stele_id",
        "category",
        "shard_index",
        "cache_key",
        "version",
        "length_bytes",
        "digest",
        "cacheable",
        "cache_capacity_bytes",
        "priority_tier",
        "priority_score",
        "window_access_count",
        "source_cost_score_ms",
        "resident_at_end",
        "allocated_bytes",
        "admission_origin",
        "last_access_seq",
        "last_eviction_order",
    ]
    with (output_dir / BUDGET_CSV_FILE).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_simulation_outputs(result: SimulationResult, output_dir: str | Path) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    old_snapshot_path = output / SNAPSHOT_FILE
    previous_snapshot = read_json(old_snapshot_path) if old_snapshot_path.is_file() else None

    write_json(output / VALIDATION_FILE, result.validation)
    write_json(output / CAPACITY_BUDGET_FILE, result.capacity_budget)
    _write_budget_table(result, output)
    write_json(
        output / HEAT_RANKING_FILE,
        {
            "schema_version": 1,
            "evaluation_logical_time_ms": result.snapshot["logical_end_time_ms"],
            "window_ms": result.dataset.config["window_ms"],
            "window_boundary": result.dataset.config["window_boundary"],
            "scoring": result.dataset.config["scoring"],
            "link_sample_at_evaluation": result.final_scores[result.rankings[0]["shard_id"]] if result.rankings else None,
            "rankings": result.rankings,
        },
    )
    write_json(
        output / PRIORITY_PLAN_FILE,
        {
            "schema_version": 1,
            "policy": "heat_and_source_cost_weighted_tier_then_priority_lru",
            "evaluation_logical_time_ms": result.snapshot["logical_end_time_ms"],
            "priority_tiers": result.dataset.config["scoring"]["tiers"],
            "resident_set": result.capacity_budget["resident_shard_ids"],
            "resident_count": result.capacity_budget["resident_count"],
            "resident_bytes": result.capacity_budget["resident_bytes"],
            "capacity_budget": result.capacity_budget,
            "records": result.rankings,
        },
    )
    write_jsonl(output / DECISIONS_FILE, result.decisions)
    write_jsonl(output / ACCOUNT_ROWS_FILE, result.account_rows)
    write_jsonl(output / PREFETCH_FILE, result.prefetch_rows)
    write_jsonl(output / WINDOW_EVENTS_FILE, result.window_events)
    write_jsonl(output / EVICTIONS_FILE, result.evictions)
    eviction_triggers: list[dict[str, Any]] = []
    for decision in result.decisions:
        if decision.get("eviction_records"):
            eviction_triggers.append(
                {
                    "trigger_request_seq": decision["seq"],
                    "trigger_logical_time_ms": decision["logical_time_ms"],
                    "trigger_request_shard_id": decision["shard_id"],
                    "eviction_ids": decision["eviction_ids"],
                    "evicted_shard_ids": decision["evicted_shard_ids"],
                    "eviction_records": decision["eviction_records"],
                    "resident_after_trigger": decision["resident_shard_ids_after"],
                    "cache_budget_after_trigger": decision["cache_budget_after"],
                }
            )
    write_json(
        output / EVICTION_SUMMARY_FILE,
        {
            "schema_version": 1,
            "policy": "priority_tier_then_lru",
            "evicted_shard_order": [record["evicted_shard_id"] for record in result.evictions],
            "eviction_count": len(result.evictions),
            "trigger_count": len(eviction_triggers),
            "triggers": eviction_triggers,
            "final_resident_set": result.capacity_budget["resident_shard_ids"],
            "capacity_budget": result.capacity_budget,
        },
    )
    write_json(output / ACCOUNTS_FILE, result.accounts)
    write_json(output / OWNERSHIP_FILE, {"schema_version": 1, "ownership": result.ownership})
    write_json(output / SNAPSHOT_FILE, result.snapshot)

    diff = build_snapshot_diff(previous_snapshot, result.snapshot)
    write_json(output / SNAPSHOT_DIFF_FILE, diff)

    snapshots_dir = output / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    immutable_path = snapshots_dir / f"snapshot_{result.snapshot['snapshot_revision']}.json"
    write_json(immutable_path, result.snapshot)

    history_path = output / SNAPSHOT_HISTORY_FILE
    history = read_json(history_path) if history_path.is_file() else {"schema_version": 1, "snapshots": []}
    history_entries = history.get("snapshots", [])
    entry = {
        "snapshot_revision": result.snapshot["snapshot_revision"],
        "snapshot_format_version": result.snapshot["snapshot_format_version"],
        "dataset_fingerprint": result.snapshot["dataset_fingerprint"],
        "record_count": len(result.snapshot["records"]),
        "request_count": result.snapshot["counts"]["request_count"],
        "eviction_count": result.snapshot["counts"]["eviction_count"],
        "resident_count": result.snapshot["counts"]["resident_count"],
    }
    if not any(item.get("snapshot_revision") == entry["snapshot_revision"] for item in history_entries):
        history_entries.append(entry)
    history_entries.sort(key=lambda item: str(item.get("snapshot_revision")))
    write_json(history_path, {"schema_version": 1, "snapshots": history_entries})

    run_report = {
        "status": "completed",
        "component_version": "1.0.0",
        "input_dir": str(result.dataset.root),
        "output_dir": str(output),
        "business_code": None,
        "snapshot_revision": result.snapshot["snapshot_revision"],
        "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
        "counts": result.snapshot["counts"],
        "hit_rate": result.accounts["summary"]["hit_rate"],
        "total_source_latency_ms": result.accounts["summary"]["total_source_latency_ms"],
        "output_files": [
            VALIDATION_FILE,
            CAPACITY_BUDGET_FILE,
            BUDGET_TABLE_FILE,
            BUDGET_CSV_FILE,
            HEAT_RANKING_FILE,
            PRIORITY_PLAN_FILE,
            DECISIONS_FILE,
            ACCOUNT_ROWS_FILE,
            PREFETCH_FILE,
            WINDOW_EVENTS_FILE,
            EVICTIONS_FILE,
            EVICTION_SUMMARY_FILE,
            ACCOUNTS_FILE,
            OWNERSHIP_FILE,
            SNAPSHOT_FILE,
            SNAPSHOT_DIFF_FILE,
            SNAPSHOT_HISTORY_FILE,
            f"snapshots/snapshot_{result.snapshot['snapshot_revision']}.json",
        ],
    }
    write_json(output / RUN_REPORT_FILE, run_report)
    return run_report


def write_validation_failure(output_dir: str | Path, error: Exception) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    if hasattr(error, "conflicts"):
        report = failure_report(error)  # type: ignore[arg-type]
        code = report["business_code"]
    else:
        report = {
            "status": "failed",
            "business_code": getattr(error, "business_code", "E_INTERNAL"),
            "error_type": type(error).__name__,
            "message": str(error),
        }
        code = report["business_code"]
    write_json(output / VALIDATION_FILE, report)
    run_report = {
        "status": "failed",
        "business_code": code,
        "error_type": type(error).__name__,
        "message": str(error),
        "output_files": [VALIDATION_FILE],
    }
    write_json(output / RUN_REPORT_FILE, run_report)
    return run_report


def run_pipeline(input_dir: str | Path, output_dir: str | Path) -> tuple[SimulationResult, dict[str, Any]]:
    dataset = load_dataset(input_dir)
    validation = validate_dataset(dataset)
    result = simulate_dataset(dataset, validation)
    report = write_simulation_outputs(result, output_dir)
    return result, report
