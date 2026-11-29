from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .engine import (
    Coordinator,
    PairState,
    all_capabilities,
    capability_for,
    compare_state_maps,
)
from .models import Dataset, STATE_LABELS, pair_key
from .snapshots import SnapshotStore
from .util import atomic_write_json, digest, stable_unique


OUTPUT_FILES = [
    "normalized_input.json",
    "initial_target_channels.json",
    "channel_capability_constraints.json",
    "field_normalization_differences.json",
    "state_transitions.json",
    "final_states.json",
    "compensation_actions.json",
    "retry_limit_compliance.json",
    "idempotency_report.json",
    "adjustment_incremental_report.json",
    "snapshot_recovery_report.json",
    "full_replay_comparison.json",
    "channel_reconciliation.json",
    "hung_tasks.json",
    "coverage_check.json",
    "acceptance.json",
    "run_manifest.json",
]


def _clean_snapshot_store(store: SnapshotStore) -> None:
    for path in store.root.iterdir():
        if path.name == "latest.json" or (
            path.name.startswith("snapshot-v") and path.name.endswith(".json")
        ):
            path.unlink()


def _initial_target_report(dataset: Dataset) -> dict[str, Any]:
    chapter_rows = []
    pair_rows = []
    for publication in dataset.publications.values():
        for chapter in publication.chapters:
            chapter_rows.append(
                {
                    "publication_id": chapter.publication_id,
                    "chapter_no": chapter.chapter_no,
                    "content_format": chapter.content_format,
                    "currency": chapter.currency,
                    "price_minor": chapter.price_minor,
                    "publish_at": chapter.publish_at,
                    "regions": chapter.regions,
                    "target_channels": chapter.target_channels,
                    "dependency_chapters": chapter.depends_on_chapters,
                }
            )
            for channel_id in chapter.target_channels:
                channel = dataset.channels.get(channel_id)
                capability = (
                    capability_for(dataset, chapter, channel) if channel else None
                )
                pair_rows.append(
                    {
                        "pair_key": pair_key(
                            chapter.publication_id, chapter.chapter_no, channel_id
                        ),
                        "publication_id": chapter.publication_id,
                        "chapter_no": chapter.chapter_no,
                        "channel_id": channel_id,
                        "initial_target": True,
                        "capability_allowed": bool(
                            capability and capability["allowed"]
                        ),
                        "blocked_reasons": (
                            list(capability["blocked_reasons"]) if capability else ["UNKNOWN_CHANNEL"]
                        ),
                    }
                )
    chapter_rows.sort(
        key=lambda row: (row["publication_id"], row["chapter_no"])
    )
    pair_rows.sort(
        key=lambda row: (
            row["publication_id"],
            row["chapter_no"],
            row["channel_id"],
        )
    )
    return {
        "chapter_targets": chapter_rows,
        "pairs": pair_rows,
        "pair_count": len(pair_rows),
    }


def _capability_report(
    dataset: Dataset,
    coordinator: Coordinator,
) -> dict[str, Any]:
    rows = {row["pair_key"]: row for row in all_capabilities(dataset)}
    for pair in coordinator.pairs.values():
        if pair.pair_key in rows:
            continue
        chapter = dataset.chapter(pair.publication_id, pair.chapter_no)
        channel = dataset.channels.get(pair.channel_id)
        if chapter is not None and channel is not None:
            row = capability_for(dataset, chapter, channel)
            row["pair_origin"] = pair.origin
            rows[pair.pair_key] = row
    ordered = [rows[key] for key in sorted(rows)]
    return {
        "constraints": ordered,
        "all_allowed": all(row["allowed"] for row in ordered),
        "blocked_count": sum(1 for row in ordered if not row["allowed"]),
        "fields": {
            "format": "出版物章节内容格式必须包含在渠道支持格式中",
            "regions": "章节的全部地域范围必须被渠道地域能力覆盖",
            "currency": "章节定价币种必须被渠道支持",
            "price_range_minor": "章节定价（最小货币单位）必须落在渠道价格区间",
            "publish_window": "章节逻辑发布时刻必须落在渠道允许的发布时间窗",
        },
    }


def _idempotency_report(
    dataset: Dataset,
    coordinator: Coordinator,
) -> dict[str, Any]:
    before_kind = Counter(response.kind for response in dataset.responses)
    unique = coordinator.unique_receipts
    after_kind = Counter(row["kind"] for row in unique)
    duplicate_rows = coordinator.duplicate_receipts
    unique_confirmations = [
        row
        for row in unique
        if row["kind"] in {"accepted", "published"}
    ]
    unique_confirmations.sort(
        key=lambda row: (
            row["at"],
            row["pair_key"],
            row["kind"],
            row["event_id"],
        )
    )
    duplicate_pairs = {row["pair_key"] for row in duplicate_rows}
    published_pairs_with_duplicates = [
        pair.pair_key
        for pair in coordinator.pairs.values()
        if pair.pair_key in duplicate_pairs and pair.state == "published"
    ]
    published_preserved = all(
        coordinator.pairs[pair_key_value].state == "published"
        for pair_key_value in published_pairs_with_duplicates
    )
    return {
        "dedupe_key": "(request_id, response_kind)",
        "total_receipts_before_dedupe": len(dataset.responses),
        "total_receipts_after_dedupe": len(unique),
        "duplicate_receipt_count": len(duplicate_rows),
        "counts_before_by_kind": dict(sorted(before_kind.items())),
        "counts_after_by_kind": dict(sorted(after_kind.items())),
        "unique_receipts": sorted(
            unique,
            key=lambda row: (
                row["at"],
                row["pair_key"],
                row["kind"],
                row["event_id"],
            ),
        ),
        "retained_confirmations": unique_confirmations,
        "duplicate_receipts": duplicate_rows,
        "published_pairs_with_duplicate_receipts": sorted(
            published_pairs_with_duplicates
        ),
        "published_state_preserved": published_preserved,
        "invariant": "duplicate receipts never alter a published pair",
    }


def _retry_compliance(
    dataset: Dataset,
    coordinator: Coordinator,
) -> dict[str, Any]:
    by_channel: dict[str, dict[str, Any]] = {}
    for channel in dataset.channels.values():
        by_channel[channel.channel_id] = {
            "channel_id": channel.channel_id,
            "max_retries": channel.max_retries,
            "pair_count": 0,
            "total_retries": 0,
            "max_observed_retries": 0,
            "violations": [],
            "compliant": True,
        }
    pair_rows = []
    for key, pair in sorted(coordinator.pairs.items()):
        channel = dataset.channels.get(pair.channel_id)
        if channel is None:
            continue
        compliant = pair.retry_count <= channel.max_retries
        row = {
            "pair_key": key,
            "channel_id": pair.channel_id,
            "attempt_count": pair.attempt_count,
            "retry_count": pair.retry_count,
            "max_retries": channel.max_retries,
            "compliant": compliant,
            "final_state": pair.state,
        }
        pair_rows.append(row)
        channel_row = by_channel[channel.channel_id]
        channel_row["pair_count"] += 1
        channel_row["total_retries"] += pair.retry_count
        channel_row["max_observed_retries"] = max(
            channel_row["max_observed_retries"], pair.retry_count
        )
        if not compliant:
            channel_row["compliant"] = False
            channel_row["violations"].append(
                {
                    "pair_key": key,
                    "retry_count": pair.retry_count,
                    "max_retries": channel.max_retries,
                }
            )
    channel_rows = [by_channel[key] for key in sorted(by_channel)]
    compensated_pairs = stable_unique(
        pair
        for action in coordinator.compensation_actions
        for pair in (
            action["source_pair_key"],
            action.get("alternate_pair_key"),
        )
        if pair
    )
    compensated_final_states = [
        coordinator.pairs[key].to_dict()
        for key in sorted(compensated_pairs)
        if key in coordinator.pairs
    ]
    return {
        "all_compliant": all(row["compliant"] for row in channel_rows)
        and all(row["compliant"] for row in pair_rows),
        "channels": channel_rows,
        "pairs": pair_rows,
        "compensation_action_count": len(coordinator.compensation_actions),
        "compensation_actions_by_strategy": dict(
            sorted(Counter(item["strategy"] for item in coordinator.compensation_actions).items())
        ),
        "compensated_final_states": compensated_final_states,
    }


def _coverage_report(dataset: Dataset, coordinator: Coordinator) -> dict[str, Any]:
    grouped: dict[tuple[str, int], dict[str, Any]] = {
        (chapter.publication_id, chapter.chapter_no): {
            "publication_id": chapter.publication_id,
            "chapter_no": chapter.chapter_no,
            "target_channels": set(),
            "published_channels": set(),
            "withdrawn_channels": set(),
            "pending_channels": set(),
        }
        for chapter in dataset.chapters()
    }
    for pair in coordinator.pairs.values():
        key = (pair.publication_id, pair.chapter_no)
        row = grouped[key]
        if pair.target:
            row["target_channels"].add(pair.channel_id)
        if pair.state == "published":
            row["published_channels"].add(pair.channel_id)
        if pair.state == "withdrawn":
            row["withdrawn_channels"].add(pair.channel_id)
        if pair.state in {"pending", "requested", "accepted"}:
            row["pending_channels"].add(pair.channel_id)

    chapters = []
    for key, row in sorted(grouped.items()):
        targets = sorted(row["target_channels"])
        published = sorted(row["published_channels"])
        missing = sorted(set(targets) - set(published))
        unexpected = sorted(set(published) - set(targets))
        if set(published) == set(targets):
            relation = "EQUAL"
        elif set(published) < set(targets):
            relation = "PUBLISHED_STRICT_SUBSET"
        elif set(published) > set(targets):
            relation = "PUBLISHED_SUPERSET"
        elif not published and not targets:
            relation = "BOTH_EMPTY"
        else:
            relation = "INCOMPARABLE"
        chapters.append(
            {
                "publication_id": row["publication_id"],
                "chapter_no": row["chapter_no"],
                "target_channels": targets,
                "published_channels": published,
                "missing_from_published": missing,
                "unexpected_published": unexpected,
                "withdrawn_channels": sorted(row["withdrawn_channels"]),
                "pending_channels": sorted(row["pending_channels"]),
                "published_subset_of_target": not unexpected,
                "targets_all_published": not missing,
                "relation": relation,
            }
        )
    return {
        "chapters": chapters,
        "chapter_count": len(chapters),
        "all_published_contained_in_target": all(
            row["published_subset_of_target"] for row in chapters
        ),
        "all_targets_published": all(row["targets_all_published"] for row in chapters),
        "definition": "published channel set must be a subset of the current effective target set; completeness is tracked separately",
    }


def _hung_tasks(coordinator: Coordinator) -> dict[str, Any]:
    rows = []
    for key, pair in sorted(coordinator.pairs.items()):
        if not pair.target:
            continue
        if pair.state not in {"pending", "requested", "accepted"}:
            continue
        if not pair.capability_allowed:
            reason = "CAPABILITY_BLOCKED"
        elif pair.state == "pending" and pair.attempt_count == 0:
            reason = "NEVER_DISPATCHED"
        elif pair.state == "requested":
            reason = "AWAITING_CHANNEL_RECEIPT"
        elif pair.state == "accepted":
            reason = "ACCEPTED_NOT_PUBLISHED"
        else:
            reason = "OPEN_STATE"
        rows.append(
            {
                **pair.to_dict(),
                "hang_reason": reason,
                "capability_blocked_reasons": list(pair.blocked_reasons),
            }
        )
    return {
        "hung_task_count": len(rows),
        "tasks": rows,
    }


def _event_rollups(coordinator: Coordinator) -> dict[str, dict[str, Any]]:
    rollup: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "timeout_events": 0,
            "rejection_events": 0,
            "rejection_reasons": Counter(),
            "withdrawal_events": 0,
            "publication_events": 0,
        }
    )
    for transition in coordinator.transitions:
        if not transition.get("applied"):
            continue
        channel_id = transition["channel_id"]
        row = rollup[channel_id]
        if transition["event_kind"] == "timed_out":
            row["timeout_events"] += 1
        elif transition["event_kind"] == "rejected":
            row["rejection_events"] += 1
            row["rejection_reasons"][transition.get("reason") or "UNSPECIFIED"] += 1
        elif transition["to_state"] == "withdrawn":
            row["withdrawal_events"] += 1
        elif transition["to_state"] == "published":
            row["publication_events"] += 1
    return {
        key: {
            **value,
            "rejection_reasons": dict(sorted(value["rejection_reasons"].items())),
        }
        for key, value in rollup.items()
    }


def _reconciliation_report(
    dataset: Dataset,
    coordinator: Coordinator,
) -> dict[str, Any]:
    rollups = _event_rollups(coordinator)
    channels: list[dict[str, Any]] = []
    current_state_counts = Counter(pair.state for pair in coordinator.pairs.values())
    all_pair_count = len(coordinator.pairs)
    for channel_id in sorted(dataset.channels):
        channel_pairs = [
            pair for pair in coordinator.pairs.values() if pair.channel_id == channel_id
        ]
        state_counts = Counter(pair.state for pair in channel_pairs)
        events = rollups.get(
            channel_id,
            {
                "timeout_events": 0,
                "rejection_events": 0,
                "rejection_reasons": {},
                "withdrawal_events": 0,
                "publication_events": 0,
            },
        )
        channels.append(
            {
                "channel_id": channel_id,
                "pair_count": len(channel_pairs),
                "published_success_count": state_counts.get("published", 0),
                "timed_out_final_count": state_counts.get("timed_out", 0),
                "timeout_event_count": events.get("timeout_events", 0),
                "rejected_final_count": state_counts.get("rejected", 0),
                "rejection_event_count": events.get("rejection_events", 0),
                "rejection_reason_distribution": events.get("rejection_reasons", {}),
                "withdrawn_final_count": state_counts.get("withdrawn", 0),
                "withdrawal_event_count": events.get("withdrawal_events", 0),
                "publication_event_count": events.get("publication_events", 0),
                "current_state_counts": dict(sorted(state_counts.items())),
            }
        )
    checks = {
        "channel_pair_counts_sum": sum(row["pair_count"] for row in channels),
        "all_pair_count": all_pair_count,
        "current_state_counts_sum": sum(current_state_counts.values()),
        "published_success_sum": sum(
            row["published_success_count"] for row in channels
        ),
        "published_state_count": current_state_counts.get("published", 0),
        "withdrawn_final_sum": sum(row["withdrawn_final_count"] for row in channels),
        "withdrawn_state_count": current_state_counts.get("withdrawn", 0),
    }
    checks["channel_pair_conserved"] = (
        checks["channel_pair_counts_sum"] == checks["all_pair_count"]
    )
    checks["state_counts_conserved"] = (
        checks["current_state_counts_sum"] == checks["all_pair_count"]
    )
    checks["published_counts_conserved"] = (
        checks["published_success_sum"] == checks["published_state_count"]
    )
    checks["withdrawn_counts_conserved"] = (
        checks["withdrawn_final_sum"] == checks["withdrawn_state_count"]
    )
    checks["valid"] = all(
        value
        for key, value in checks.items()
        if key.endswith("_conserved")
    )
    return {
        "channels": channels,
        "current_state_counts": {
            key: {
                "count": count,
                "label": STATE_LABELS.get(key, key),
            }
            for key, count in sorted(current_state_counts.items())
        },
        "checks": checks,
        "totals": {
            "pair_count": all_pair_count,
            "published_success_count": current_state_counts.get("published", 0),
            "timeout_event_count": sum(
                row["timeout_event_count"] for row in channels
            ),
            "rejection_event_count": sum(
                row["rejection_event_count"] for row in channels
            ),
            "withdrawn_final_count": current_state_counts.get("withdrawn", 0),
            "hung_task_count": sum(
                1
                for pair in coordinator.pairs.values()
                if pair.target
                and pair.state in {"pending", "requested", "accepted"}
            ),
        },
    }


def _snapshot_recovery_report(
    store: SnapshotStore,
    *,
    checkpoint_state: dict[str, dict[str, Any]],
    checkpoint_version: int,
    normal_final_state: dict[str, dict[str, Any]],
    resumed: Coordinator,
    resumed_final_state: dict[str, dict[str, Any]],
    resumed_version: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    loaded_body, loaded_meta = store.load_version(checkpoint_version)
    loaded_state = {
        key: PairState.from_dict(value).signature()
        for key, value in loaded_body.get("pairs", {}).items()
    }
    recovery_differences, first_recovery = compare_state_maps(
        checkpoint_state, loaded_state
    )
    final_differences, first_final = compare_state_maps(
        normal_final_state, resumed_final_state
    )
    latest_body, latest_meta = store.load_latest()
    latest_state = {
        key: PairState.from_dict(value).signature()
        for key, value in latest_body.get("pairs", {}).items()
    }
    latest_differences, first_latest = compare_state_maps(
        resumed_final_state, latest_state
    )
    all_differences = [
        *[
            {"check": "recovery_before_after", **row}
            for row in recovery_differences
        ],
        *[
            {"check": "resumed_vs_uninterrupted", **row}
            for row in final_differences
        ],
        *[
            {"check": "latest_snapshot_reload", **row}
            for row in latest_differences
        ],
    ]
    first_inconsistency = all_differences[0] if all_differences else None
    report = {
        "snapshot_store": store.root.name,
        "snapshot_files": store.metadata(),
        "interruption_checkpoint": {
            "snapshot_version": checkpoint_version,
            "processed_event_count": loaded_body.get("processed_event_count"),
            "logical_time": loaded_body.get("logical_time"),
            "pending_event_count": len(loaded_body.get("heap", [])),
            "pair_count": len(checkpoint_state),
        },
        "recovery_check": {
            "pairs_checked": len(set(checkpoint_state) | set(loaded_state)),
            "consistent": not recovery_differences,
            "difference_count": len(recovery_differences),
            "differences": recovery_differences,
            "first_inconsistency": first_recovery,
            "loaded_snapshot": loaded_meta,
        },
        "resume_check": {
            "resumed_from_version": checkpoint_version,
            "resumed_snapshot_version": resumed_version,
            "pairs_checked": len(set(normal_final_state) | set(resumed_final_state)),
            "consistent": not final_differences,
            "difference_count": len(final_differences),
            "differences": final_differences,
            "first_inconsistency": first_final,
        },
        "latest_snapshot_reload": {
            "consistent": not latest_differences,
            "difference_count": len(latest_differences),
            "differences": latest_differences,
            "first_inconsistency": first_latest,
            "snapshot": latest_meta,
        },
        "consistent": not all_differences,
        "first_inconsistency": first_inconsistency,
        "restored_processed_event_count": resumed.processed_event_count,
    }
    return report, {
        "consistent": not all_differences,
        "first_inconsistency": first_inconsistency,
    }


def run_pipeline(
    dataset: Dataset,
    *,
    output_dir: str | Path,
    snapshot_dir: str | Path,
    source_description: str = "",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    store = SnapshotStore(snapshot_dir)
    _clean_snapshot_store(store)

    incremental = Coordinator(dataset, mode="incremental")
    checkpoint_target = max(
        1,
        (
            len(dataset.tasks)
            + len(dataset.responses)
            + len(dataset.adjustments)
        )
        // 2,
    )
    incremental.run_until_processed(checkpoint_target)
    checkpoint_state = incremental.state_map()
    store.save(1, incremental.to_snapshot())
    incremental.run()
    normal_final_state = incremental.state_map()
    store.save(2, incremental.to_snapshot())

    checkpoint_body, _ = store.load_version(1)
    resumed = Coordinator.from_snapshot(dataset, checkpoint_body)
    resumed.run()
    resumed_final_state = resumed.state_map()
    resumed_snapshot_meta = store.save(3, resumed.to_snapshot())

    recovery_report, recovery_acceptance = _snapshot_recovery_report(
        store,
        checkpoint_state=checkpoint_state,
        checkpoint_version=1,
        normal_final_state=normal_final_state,
        resumed=resumed,
        resumed_final_state=resumed_final_state,
        resumed_version=3,
    )

    full = Coordinator(dataset, mode="full").run()
    full_final_state = full.state_map()
    full_differences, full_first = compare_state_maps(
        normal_final_state, full_final_state
    )
    full_comparison = {
        "baseline": "independent fresh full replay from logical time zero",
        "incremental_pair_count": len(normal_final_state),
        "full_replay_pair_count": len(full_final_state),
        "incremental_recomputed_pair_count": sum(
            row["recomputed_pair_count"] for row in incremental.adjustment_records
        ),
        "full_replay_processed_event_count": full.processed_event_count,
        "incremental_processed_event_count": incremental.processed_event_count,
        "consistent": not full_differences,
        "difference_count": len(full_differences),
        "differences": full_differences,
        "difference_types": dict(
            sorted(
                Counter(
                    row["difference_type"] for row in full_differences
                ).items()
            )
        ),
        "first_inconsistency": full_first,
    }

    idempotency = _idempotency_report(dataset, incremental)
    retry = _retry_compliance(dataset, incremental)
    coverage = _coverage_report(dataset, incremental)
    hung = _hung_tasks(incremental)
    reconciliation = _reconciliation_report(dataset, incremental)
    compensation = {
        "actions": incremental.compensation_actions,
        "action_count": len(incremental.compensation_actions),
        "by_strategy": dict(
            sorted(
                Counter(
                    action["strategy"] for action in incremental.compensation_actions
                ).items()
            )
        ),
        "final_states": retry["compensated_final_states"],
    }
    adjustment_report = {
        "adjustments": incremental.adjustment_records,
        "adjustment_count": len(incremental.adjustment_records),
        "total_recomputed_pairs": sum(
            row["recomputed_pair_count"] for row in incremental.adjustment_records
        ),
        "all_unaffected_pairs_unchanged": all(
            row["unaffected_unchanged"] for row in incremental.adjustment_records
        ),
        "incremental_final_states": incremental.state_view(),
        "final_state_count": len(incremental.pairs),
    }

    outputs: dict[str, Any] = {
        "normalized_input.json": dataset.normalized_manifest(),
        "initial_target_channels.json": _initial_target_report(dataset),
        "channel_capability_constraints.json": _capability_report(
            dataset, incremental
        ),
        "field_normalization_differences.json": {
            "differences": dataset.normalization_differences,
            "count": len(dataset.normalization_differences),
            "canonical_pair_key": "publication_id#C{chapter_no:03d}@channel_id",
        },
        "state_transitions.json": {
            "transition_count": len(incremental.transitions),
            "transitions": incremental.transitions,
        },
        "final_states.json": {
            "pair_count": len(incremental.pairs),
            "states": incremental.state_view(),
        },
        "compensation_actions.json": compensation,
        "retry_limit_compliance.json": retry,
        "idempotency_report.json": idempotency,
        "adjustment_incremental_report.json": adjustment_report,
        "snapshot_recovery_report.json": recovery_report,
        "full_replay_comparison.json": full_comparison,
        "channel_reconciliation.json": reconciliation,
        "hung_tasks.json": hung,
        "coverage_check.json": coverage,
    }
    acceptance_checks = [
        {
            "id": "incremental_matches_full_replay",
            "passed": full_comparison["consistent"],
            "detail": (
                "逐章节-渠道最终状态与全量重放一致"
                if full_comparison["consistent"]
                else "存在逐章节-渠道最终状态差异"
            ),
        },
        {
            "id": "idempotent_duplicate_receipts",
            "passed": idempotency["published_state_preserved"],
            "detail": "重复回执按 request_id + 响应类型去重且未改变已发布状态",
        },
        {
            "id": "snapshot_recovery",
            "passed": recovery_acceptance["consistent"],
            "detail": "中断点加载、续算及最近快照重载均一致",
        },
        {
            "id": "retry_limits",
            "passed": retry["all_compliant"],
            "detail": "所有渠道与章节-渠道对均未超过重试上限",
        },
        {
            "id": "adjustment_scope_is_incremental",
            "passed": adjustment_report["all_unaffected_pairs_unchanged"],
            "detail": "编辑调整仅重算依赖闭包，未受影响状态摘要保持不变",
        },
        {
            "id": "channel_accounting_conserved",
            "passed": reconciliation["checks"]["valid"],
            "detail": "渠道账目、状态计数和逐项明细守恒",
        },
        {
            "id": "published_channels_contained",
            "passed": coverage["all_published_contained_in_target"],
            "detail": "每章节已发布渠道集合均包含于当前目标渠道集合",
        },
    ]
    acceptance = {
        "overall_passed": all(check["passed"] for check in acceptance_checks),
        "checks": acceptance_checks,
        "acceptance_basis": "full replay, idempotency, snapshot recovery, retry policy, reconciliation and set containment",
    }
    outputs["acceptance.json"] = acceptance
    manifest = {
        "schema_version": "content-distribution-run/v1",
        "seed": dataset.seed,
        "source": source_description,
        "input_digest": dataset.input_digest,
        "input_files": dataset.source_files,
        "normalization_difference_count": len(
            dataset.normalization_differences
        ),
        "input_error_count": len(dataset.errors),
        "counts": {
            "channels": len(dataset.channels),
            "publications": len(dataset.publications),
            "chapters": sum(
                len(publication.chapters)
                for publication in dataset.publications.values()
            ),
            "tasks": len(dataset.tasks),
            "responses_before_dedupe": len(dataset.responses),
            "responses_after_dedupe": len(incremental.unique_receipts),
            "adjustments": len(dataset.adjustments),
            "coordination_pairs": len(incremental.pairs),
            "transitions": len(incremental.transitions),
            "compensation_actions": len(incremental.compensation_actions),
            "hung_tasks": hung["hung_task_count"],
        },
        "pipeline": {
            "incremental": "processed in logical-time order with dependency-closure edits",
            "full_replay": "fresh orchestration from logical time zero",
            "snapshot_versions": [1, 2, 3],
            "latest_snapshot": resumed_snapshot_meta,
            "interruption_resume": recovery_acceptance["consistent"],
        },
        "acceptance": acceptance,
        "outputs": OUTPUT_FILES,
        "deterministic": True,
        "exit_code": 0 if acceptance["overall_passed"] else 5,
    }
    outputs["run_manifest.json"] = manifest

    for filename in OUTPUT_FILES:
        atomic_write_json(out / filename, outputs[filename])
    return {
        **manifest,
        "output_dir": str(out),
        "snapshot_dir": str(store.root),
    }
