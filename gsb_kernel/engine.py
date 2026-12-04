"""High-level orchestration for the four CLI drill actions plus queries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import GSBError, LedgerNotReady
from .fault import INITIAL_RULE, plan_fault_remap
from .hashcore import build_intervals, hash_fields
from .ledger import Ledger, utc_now
from .loader import LoadedBundle
from .metrics import compute_member_metrics, compute_skew, metrics_map
from .migration import apply_moves, find_minimal_migration
from .models import PRIORITY_NAMES, FaultEvent
from .shaping import compute_shaping
def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    return target


def members_map(bundle: LoadedBundle) -> dict[str, Any]:
    return {member.link_id: member for member in bundle.members}


def _assignment_rows(
    bundle: LoadedBundle,
    assignment: dict[str, str],
    hash_values: dict[str, int],
    stage: str,
) -> list[dict[str, Any]]:
    health_by_link = {m.link_id: m.health for m in bundle.members}
    rows: list[dict[str, Any]] = []
    for stream in sorted(bundle.streams, key=lambda s: s.stream_id):
        owner = assignment[stream.stream_id]
        health = health_by_link.get(owner, "down")
        if health == "healthy":
            state = "assigned"
        elif health == "degraded":
            state = "owner_degraded"
        else:
            state = "owner_unavailable"
        rows.append(
            {
                "stream_id": stream.stream_id,
                "hash_value": hash_values[stream.stream_id],
                "to_link_id": owner,
                "initial_link_id": owner,
                "assignment_state": state,
                "stage": stage,
            }
        )
    return rows


def run_load(
    bundle: LoadedBundle,
    db_path: str | Path,
    *,
    reset: bool = True,
    report_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate -> hash map -> metrics/skew -> shaping -> SQLite ledger."""
    ledger = Ledger(db_path, reset=reset)
    try:
        run_id = ledger.new_run(
            "load",
            seed=bundle.config.seed,
            config=bundle.config.to_dict(),
            note="initial weighted hash mapping",
        )
        ledger.record_issues(run_id, bundle.issues)
        ledger.upsert_streams(run_id, bundle.streams)
        ledger.upsert_members(run_id, bundle.members)

        if not bundle.members:
            raise GSBError(
                "没有合规的成员链路，无法构建加权哈希区间；"
                "请查看 validation_errors 表或 reports/validation_issues.json"
            )

        link_ids = [member.link_id for member in bundle.members]
        weights = [member.weight for member in bundle.members]
        interval_plan = build_intervals(link_ids, weights)
        seed = bundle.config.seed

        assignment: dict[str, str] = {}
        hash_values: dict[str, int] = {}
        ownership_rows: list[dict[str, Any]] = []
        for stream in sorted(bundle.streams, key=lambda s: s.stream_id):
            hash_value = hash_fields(seed, **stream.hash_kwargs())
            owner = interval_plan.owner(hash_value)
            assignment[stream.stream_id] = owner
            hash_values[stream.stream_id] = hash_value
            ownership_rows.append(
                {
                    "stream_id": stream.stream_id,
                    "hash_value": hash_value,
                    "seed": seed,
                    "from_link_id": None,
                    "to_link_id": owner,
                    "rule": INITIAL_RULE,
                    "reason": (
                        f"五元组+种子 {seed} 的 FNV-1a 哈希 {hash_value} "
                        f"按权重区间归属 {owner}"
                    ),
                    "detail": {
                        "interval": {
                            "start": interval_plan.interval_of(owner)[0],
                            "end": interval_plan.interval_of(owner)[1],
                        }
                    },
                }
            )

        ledger.append_ownership(run_id, "initial", "initial_assign", ownership_rows)
        current_rows = _assignment_rows(bundle, assignment, hash_values, "initial")
        state_by_stream = {row["stream_id"]: row["assignment_state"] for row in current_rows}
        ledger.upsert_current(run_id, current_rows, reset=True)
        ledger.init_runtime_from_members(run_id, bundle.members)

        metrics = compute_member_metrics(bundle.streams, bundle.members, assignment)
        skew = compute_skew(metrics)
        ledger.insert_metrics(run_id, "initial", metrics, skew)

        shaping = compute_shaping(bundle.streams, bundle.members, assignment, bundle.config)
        ledger.save_shaping(run_id, "initial", shaping)

        if report_dir is not None:
            write_json(
                Path(report_dir) / "normalized_streams.json",
                {
                    "generated_at": utc_now(),
                    "hash_seed": seed,
                    "count": len(bundle.streams),
                    "streams": [s.to_normalized() for s in bundle.streams],
                },
            )
            write_json(
                Path(report_dir) / "normalized_members.json",
                {
                    "generated_at": utc_now(),
                    "count": len(bundle.members),
                    "members": [m.to_normalized() for m in bundle.members],
                },
            )
            write_json(
                Path(report_dir) / "validation_issues.json",
                {
                    "count": len(bundle.issues),
                    "issues": [issue.to_dict() for issue in bundle.issues],
                },
            )

        issue_codes: dict[str, int] = {}
        for issue in bundle.issues:
            issue_codes[issue.code] = issue_codes.get(issue.code, 0) + 1

        return {
            "action": "load",
            "run_id": run_id,
            "db_path": str(ledger.path),
            "seed": seed,
            "overload_threshold": bundle.config.threshold,
            "counts": {
                "streams_loaded": len(bundle.streams),
                "members_loaded": len(bundle.members),
                "fault_events_loaded": len(bundle.events),
                "validation_issues": len(bundle.issues),
            },
            "validation_error_codes": issue_codes,
            "issues": [issue.to_dict() for issue in bundle.issues],
            "interval_plan": interval_plan.to_dict(),
            "assignments": [
                {
                    "stream_id": stream.stream_id,
                    "priority": stream.priority,
                    "priority_name": PRIORITY_NAMES[stream.priority],
                    "bandwidth_mbps": stream.bandwidth_mbps,
                    "hash_value": hash_values[stream.stream_id],
                    "link_id": assignment[stream.stream_id],
                    "health": health_by_link(bundle, assignment[stream.stream_id]),
                    "assignment_state": state_by_stream[stream.stream_id],
                }
                for stream in sorted(bundle.streams, key=lambda s: s.stream_id)
            ],
            "member_metrics": [metric.to_dict() for metric in metrics],
            "skew": skew.to_dict(),
            "shaping": shaping.to_dict(),
            "table_counts": ledger.table_counts(),
        }
    finally:
        ledger.close()


def health_by_link(bundle: LoadedBundle, link_id: str) -> str:
    for member in bundle.members:
        if member.link_id == link_id:
            return member.health
    return "down"


def _require_loaded(ledger: Ledger) -> dict[str, str]:
    assignment = ledger.current_assignment_map()
    if not assignment:
        raise LedgerNotReady(
            "账本中没有当前归属记录，请先运行 `gsb load` 装载流清单与成员状态"
        )
    return assignment


def run_migrate(
    bundle: LoadedBundle,
    db_path: str | Path,
    *,
    member_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    ledger = Ledger(db_path)
    try:
        assignment = _require_loaded(ledger)
        run_id = ledger.new_run(
            "migrate", config=bundle.config.to_dict(),
            note="minimum migration set search" + (" (dry-run)" if dry_run else ""),
        )
        members = members_map(bundle)
        runtime = ledger.runtime_map()
        available = [
            member.link_id
            for member in bundle.members
            if runtime.get(member.link_id, {}).get("runtime_health", member.health) != "down"
        ]
        threshold = bundle.config.threshold
        epsilon = bundle.config.epsilon

        before_metrics = compute_member_metrics(bundle.streams, bundle.members, assignment)
        before_map = metrics_map(before_metrics)

        if member_id is not None:
            if member_id not in members:
                from .errors import GSBError

                raise GSBError(f"指定的成员链路 {member_id} 不在已装载成员表中")
            sources = [member_id]
        else:
            sources = sorted(
                lid for lid, metric in before_map.items() if metric.utilization > threshold
            )

        working = dict(assignment)
        plans: list[dict[str, Any]] = []
        applied = False
        all_moves = []
        for source in sources:
            migration_id = f"MIG-{run_id.split('-')[-1][:8]}-{source}"
            plan = find_minimal_migration(
                source,
                streams=bundle.streams,
                members=members,
                assignment=working,
                threshold=threshold,
                migration_id=migration_id,
                available_link_ids=available,
                epsilon=epsilon,
            )
            ledger.save_migration(run_id, plan)
            plans.append(plan.to_dict())

            if plan.feasible and plan.moves and not dry_run:
                seed = bundle.config.seed
                ownership_rows = []
                for move in plan.moves:
                    stream = next(s for s in bundle.streams if s.stream_id == move.stream_id)
                    hash_value = hash_fields(seed, **stream.hash_kwargs())
                    ownership_rows.append(
                        {
                            "stream_id": move.stream_id,
                            "hash_value": hash_value,
                            "seed": seed,
                            "from_link_id": move.from_link_id,
                            "to_link_id": move.to_link_id,
                            "rule": INITIAL_RULE.replace("weighted_interval", "migration_search"),
                            "reason": move.reason,
                            "detail": {"migration_id": migration_id},
                        }
                    )
                ledger.append_ownership(run_id, "migration", "migrate", ownership_rows)
                ledger.update_current_moves(run_id, plan.moves, "migration", "migrated")
                working = apply_moves(working, plan.moves)
                applied = True
                all_moves.extend(plan.moves)

        metrics_after = None
        skew_after = None
        shaping_after = None
        if applied:
            metrics_after = compute_member_metrics(bundle.streams, bundle.members, working)
            skew_after = compute_skew(metrics_after)
            ledger.insert_metrics(run_id, "after_migration", metrics_after, skew_after)
            shaping_after = compute_shaping(bundle.streams, bundle.members, working, bundle.config)
            ledger.save_shaping(run_id, "after_migration", shaping_after)

        return {
            "action": "migrate",
            "run_id": run_id,
            "db_path": str(ledger.path),
            "dry_run": dry_run,
            "threshold": threshold,
            "overloaded_sources": sources,
            "plans": plans,
            "applied_moves": [move.to_dict() for move in all_moves],
            "assignment_after": working if applied else assignment,
            "member_metrics_after": [m.to_dict() for m in metrics_after] if metrics_after else None,
            "skew_after": skew_after.to_dict() if skew_after else None,
            "shaping_after": shaping_after.to_dict() if shaping_after else None,
            "table_counts": ledger.table_counts(),
        }
    finally:
        ledger.close()


def run_fault(
    bundle: LoadedBundle,
    db_path: str | Path,
    *,
    event_id: str | None = None,
    adhoc_link: str | None = None,
    adhoc_type: str = "fault",
) -> dict[str, Any]:
    ledger = Ledger(db_path)
    try:
        assignment = _require_loaded(ledger)
        run_id = ledger.new_run(
            "fault", config=bundle.config.to_dict(), note="fault drill / remap"
        )
        members = members_map(bundle)
        runtime_rows = ledger.runtime_map()
        runtime_health = {
            link_id: row.get("runtime_health") or members[link_id].health
            for link_id, row in runtime_rows.items()
            if link_id in members
        }
        for member in bundle.members:
            runtime_health.setdefault(member.link_id, member.health)

        if event_id is not None:
            selected = [event for event in bundle.events if event.event_id == event_id]
            if not selected:
                from .errors import GSBError

                raise GSBError(
                    f"故障事件文件中找不到 event_id={event_id}（可用: "
                    f"{[e.event_id for e in bundle.events]}）"
                )
            events = selected
        elif adhoc_link is not None:
            events = [
                FaultEvent(
                    event_id=f"ADHOC-{adhoc_type.upper()}-{adhoc_link}-{run_id.split('-')[-1][:8]}",
                    link_id=adhoc_link,
                    event_type=adhoc_type,
                    ts=utc_now(),
                    reason=f"命令行临时注入的 {adhoc_type} 演练事件",
                )
            ]
        else:
            events = list(bundle.events)

        working = dict(assignment)
        event_results: list[dict[str, Any]] = []
        held_stream_ids: list[str] = []

        for event in events:
            if event.link_id not in members:
                from .errors import GSBError

                raise GSBError(f"故障事件引用未知链路 {event.link_id}")
            ledger.record_fault_event(run_id, event)

            if event.event_type == "fault":
                runtime_health[event.link_id] = "down"
                ledger.update_runtime_health(
                    event.link_id, "down", effective_weight=0.0,
                    detail={"event_id": event.event_id, "reason": event.reason},
                )
                switches = plan_fault_remap(
                    event,
                    streams=bundle.streams,
                    members=members,
                    assignment=working,
                    runtime_health=runtime_health,
                    config=bundle.config,
                )
                switch_dicts = [switch.to_dict() for switch in switches]
                ledger.insert_fault_switches(run_id, event.event_id, switch_dicts)

                ownership_rows: list[dict[str, Any]] = []
                changes: list[tuple[str, str, str, str]] = []
                for switch in switches:
                    ownership_rows.append(
                        {
                            "stream_id": switch.stream_id,
                            "hash_value": switch.hash_value,
                            "seed": bundle.config.seed,
                            "from_link_id": switch.from_link_id,
                            "to_link_id": switch.to_link_id,
                            "rule": switch.rule,
                            "reason": switch.reason,
                            "detail": switch.detail,
                        }
                    )
                    if switch.to_link_id is not None:
                        working[switch.stream_id] = switch.to_link_id
                        changes.append(
                            (switch.stream_id, switch.to_link_id, "fault_remapped", "fault")
                        )
                    else:
                        changes.append(
                            (switch.stream_id, switch.from_link_id, "fault_pool_exhausted", "fault")
                        )
                if ownership_rows:
                    ledger.append_ownership(run_id, "fault", "fault_remap", ownership_rows)
                if changes:
                    ledger.update_current_assignment(run_id, changes)

                affected = [
                    {
                        "stream_id": switch.stream_id,
                        "from_link_id": switch.from_link_id,
                        "to_link_id": switch.to_link_id,
                        "hash_value": switch.hash_value,
                        "reason": switch.reason,
                    }
                    for switch in switches
                ]
                ledger.mark_fault_event_processed(
                    event.event_id,
                    {"switch_count": len(switches), "affected_stream_ids": [a["stream_id"] for a in affected]},
                )
                event_results.append(
                    {
                        "event": event.to_dict(),
                        "event_type": "fault",
                        "switch_count": len(switches),
                        "affected_flows": affected,
                        "remapped": sum(1 for s in switches if s.to_link_id is not None),
                        "unmapped": sum(1 for s in switches if s.to_link_id is None),
                    }
                )

            else:  # recover: no automatic reversion
                base_health = members[event.link_id].health
                runtime_health[event.link_id] = base_health
                health_factor = bundle.config.health_factor.get(base_health, 1.0)
                restored_weight = float(members[event.link_id].weight) * float(health_factor)
                ledger.update_runtime_health(
                    event.link_id,
                    base_health,
                    effective_weight=restored_weight,
                    return_state="pending_return",
                    detail={"event_id": event.event_id, "reason": event.reason, "policy": "no_auto_revert"},
                )
                prior = ledger.switches_from_link(event.link_id)
                held_ids = sorted({row["stream_id"] for row in prior})
                held_stream_ids.extend(held_ids)
                hold_rows = []
                hold_changes = []
                for stream_id in held_ids:
                    current_owner = working.get(stream_id) or assignment.get(stream_id)
                    hold_rows.append(
                        {
                            "stream_id": stream_id,
                            "hash_value": _hash_for(bundle, stream_id),
                            "seed": bundle.config.seed,
                            "from_link_id": current_owner,
                            "to_link_id": current_owner,
                            "rule": "recovery_hold:no_auto_revert",
                            "reason": (
                                f"成员 {event.link_id} 恢复（事件 {event.event_id}）；"
                                f"按策略不自动回抢已迁移流，{stream_id} 保持归属 {current_owner}；"
                                f"{event.link_id} 标记为待回迁(pending_return)"
                            ),
                            "detail": {
                                "recovered_link_id": event.link_id,
                                "event_id": event.event_id,
                                "return_state": "pending_return",
                            },
                        }
                    )
                    hold_changes.append((stream_id, current_owner, "fault_remapped_hold", "recovery_hold"))
                if hold_rows:
                    ledger.append_ownership(run_id, "recovery_hold", "recovery_hold", hold_rows)
                    ledger.update_current_assignment(run_id, hold_changes)
                ledger.mark_fault_event_processed(
                    event.event_id,
                    {
                        "recovered_link_id": event.link_id,
                        "return_state": "pending_return",
                        "held_streams": held_ids,
                        "reverted": False,
                    },
                )
                event_results.append(
                    {
                        "event": event.to_dict(),
                        "event_type": "recover",
                        "recovered_link_id": event.link_id,
                        "return_state": "pending_return",
                        "held_streams": held_ids,
                        "reverted": False,
                        "note": "恢复后不自动回抢；待回迁状态已写入 member_runtime 与归属账本",
                    }
                )

        metrics_after = compute_member_metrics(bundle.streams, bundle.members, working)
        skew_after = compute_skew(metrics_after)
        ledger.insert_metrics(run_id, "after_fault", metrics_after, skew_after)
        shaping_after = compute_shaping(bundle.streams, bundle.members, working, bundle.config)
        ledger.save_shaping(run_id, "after_fault", shaping_after)

        return {
            "action": "fault",
            "run_id": run_id,
            "db_path": str(ledger.path),
            "processed_events": len(events),
            "event_results": event_results,
            "held_stream_ids": sorted(set(held_stream_ids)),
            "assignment_after": working,
            "member_metrics_after": [m.to_dict() for m in metrics_after],
            "skew_after": skew_after.to_dict(),
            "shaping_after": shaping_after.to_dict(),
            "runtime": ledger.runtime_map(),
            "table_counts": ledger.table_counts(),
        }
    finally:
        ledger.close()


def _hash_for(bundle: LoadedBundle, stream_id: str) -> int:
    stream = next((s for s in bundle.streams if s.stream_id == stream_id), None)
    if stream is None:
        return 0
    return hash_fields(bundle.config.seed, **stream.hash_kwargs())


def run_shaping(bundle: LoadedBundle, db_path: str | Path) -> dict[str, Any]:
    ledger = Ledger(db_path)
    try:
        assignment = _require_loaded(ledger)
        run_id = ledger.new_run("shaping", config=bundle.config.to_dict(),
                                note="priority token-bucket recompute on current assignment")
        result = compute_shaping(bundle.streams, bundle.members, assignment, bundle.config)
        ledger.save_shaping(run_id, "current_shaping", result)
        violations = [total for total in result.totals if not total["within_capacity"]]
        return {
            "action": "shaping",
            "run_id": run_id,
            "db_path": str(ledger.path),
            "stage": "current_shaping",
            "capacity_violations": violations,
            "shaping": result.to_dict(),
            "table_counts": ledger.table_counts(),
        }
    finally:
        ledger.close()


def run_render(
    bundle: LoadedBundle,
    db_path: str | Path,
    *,
    member_id: str | None = None,
    stream_id: str | None = None,
) -> dict[str, Any]:
    ledger = Ledger(db_path)
    try:
        current = {row["stream_id"]: row for row in ledger.current_assignment_rows()}
        if not current:
            raise LedgerNotReady(
                "账本中没有归属记录，请先运行 `python3 main.py load`"
            )
        seed = bundle.config.seed
        interval_plan = build_intervals(
            [m.link_id for m in bundle.members], [m.weight for m in bundle.members]
        )
        stream_by_id = {s.stream_id: s for s in bundle.streams}
        assignments = []
        for sid in sorted(current):
            if stream_id and sid != stream_id:
                continue
            row = current[sid]
            owner = row["current_link_id"]
            if member_id and owner != member_id and row["initial_link_id"] != member_id:
                continue
            stream = stream_by_id.get(sid)
            assignments.append(
                {
                    "stream_id": sid,
                    "priority": stream.priority if stream else None,
                    "bandwidth_mbps": stream.bandwidth_mbps if stream else None,
                    "hash_value": int(row["hash_value"]),
                    "initial_link_id": row["initial_link_id"],
                    "current_link_id": owner,
                    "assignment_state": row["assignment_state"],
                    "updated_stage": row["updated_stage"],
                }
            )
        return {
            "action": "render",
            "db_path": str(ledger.path),
            "seed": seed,
            "interval_plan": interval_plan.to_dict(),
            "filter": {"member_id": member_id, "stream_id": stream_id},
            "assignments": assignments,
        }
    finally:
        ledger.close()

def run_query(db_path: str | Path, *, stream_id: str | None, member_id: str | None) -> dict[str, Any]:
    ledger = Ledger(db_path)
    try:
        if stream_id:
            return {"action": "query", "query_type": "stream", **ledger.history_for_stream(stream_id)}
        if member_id:
            return {"action": "query", "query_type": "member", **ledger.history_for_member(member_id)}
        return {
            "action": "query",
            "table_counts": ledger.table_counts(),
            "current_assignments": ledger.current_assignment_rows(),
        }
    finally:
        ledger.close()
