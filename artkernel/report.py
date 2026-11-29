from __future__ import annotations

import csv
import io
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .engine import (
    compute_plan,
    compare_plans,
    replay_events,
    run_incremental,
)
from .sample import (
    SAMPLE_ID,
    load_sample,
    state_from_sample,
)
from .util import (
    canonical_json,
    sha256_file,
    sha256_value,
    write_json,
    write_text,
)


OUTPUT_DESCRIPTIONS = {
    "summary.json": "运行摘要、判定统计、人工边界核验",
    "decisions.json": "最终逐制品逐通道判定",
    "decisions.csv": "逐制品逐通道判定的表格视图",
    "policies.normalized.json": "三条 schema 策略归一、来源版本与覆盖记录",
    "topology.json": "仓库图/SCC/环/可达性与制品依赖图",
    "batches.json": "镜像批次、批次字节数、容量暂缓清单",
    "deferred.csv": "暂缓制品表格视图",
    "incremental.json": "事件闭包、增量重镜像结果与检查点复核",
    "full-baseline.json": "独立全量重镜像基准",
    "comparison.json": "增量与全量逐制品逐通道比对",
    "ledger.json": "通道字节/带宽账目与守恒校验",
    "cleanup.json": "孤儿及断链清理候选与一致性审计",
    "cleanup.csv": "清理候选表格视图",
    "batches.csv": "批次明细表格视图",
    "dual-review.json": "策略回退/拓扑变更后的双重口径复核",
}


def _csv_text(rows: list[dict[str, Any]], columns: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n"
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def _boundary_checks(
    sample_meta: dict[str, Any],
    incremental: dict[str, Any],
    comparison: dict[str, Any],
) -> list[dict[str, Any]]:
    index = incremental["decision_index"]
    pre_new = index.get("pre-stable|acme/new@1.1.0", {})
    pre_tiny = index.get("pre-stable|acme/tiny@1.0.0", {})
    dr_batches = [
        batch
        for batch in incremental["batches"]
        if batch["channel"] == "dr-stable"
    ]
    dr_first = dr_batches[0] if dr_batches else {}
    dr_items = [item["artifact_id"] for item in dr_first.get("items", [])]
    expected_cycle = set(
        sample_meta.get("manual_boundaries", {})
        .get("artifact_cycle", [])
    )
    detected_cycle = set()
    for cycle in incremental["dependency_graph"]["cycles"]:
        detected_cycle.update(cycle)
    repo_cycle_members = set(
        sample_meta.get("manual_boundaries", {}).get("repo_cycle", [])
    )
    repo_cycle_detected = any(
        repo_cycle_members.issubset(set(cycle))
        for cycle in incremental["topology"]["cycles"]
    )
    checks = [
        {
            "name": "pre_quota_exact_boundary",
            "passed": pre_new.get("decision") == "mirrorable"
            and pre_new.get("quota_after_bytes") == 0,
            "observed": {
                "decision": pre_new.get("decision"),
                "quota_after_bytes": pre_new.get("quota_after_bytes"),
            },
            "expected": "new 恰好填满 pre 的 900 字节配额",
        },
        {
            "name": "pre_quota_over_by_one",
            "passed": pre_tiny.get("decision") == "capacity_insufficient"
            and pre_tiny.get("quota_projected_bytes") == -1,
            "observed": {
                "decision": pre_tiny.get("decision"),
                "quota_projected_bytes": pre_tiny.get(
                    "quota_projected_bytes"
                ),
            },
            "expected": "tiny 超配额 1 字节并暂缓",
        },
        {
            "name": "dr_batch_bandwidth_exact",
            "passed": dr_first.get("total_bytes") == 250
            and len(dr_items) == 2
            and dr_items[0] == "acme/dr-tool@1.0.0",
            "observed": {
                "total_bytes": dr_first.get("total_bytes"),
                "items": dr_items,
            },
            "expected": "dr 批次 120+130=250，依赖先于被依赖者",
        },
        {
            "name": "artifact_dependency_cycle",
            "passed": expected_cycle.issubset(detected_cycle),
            "observed": sorted(detected_cycle),
            "expected": "检测到人工构造的制品依赖环",
        },
        {
            "name": "repo_cycle",
            "passed": repo_cycle_detected,
            "observed": incremental["topology"]["cycles"],
            "expected": "检测到 pre/dr 仓库镜像环",
        },
        {
            "name": "policy_overrides_recorded",
            "passed": bool(
                incremental["policy"]["overridden_rules"]
            ),
            "observed": len(incremental["policy"]["overridden_rules"]),
            "expected": "保留被新版本覆盖的规则条目",
        },
        {
            "name": "incremental_equals_full",
            "passed": comparison["consistent"],
            "observed": comparison["mismatch_count"],
            "expected": "逐制品逐通道完全一致",
        },
    ]
    return checks


def _dual_review(
    audit: list[dict[str, Any]],
    comparison: dict[str, Any],
) -> dict[str, Any]:
    checkpoints = [
        {
            "seq": row["seq"],
            "type": row["type"],
            **row["dual_caliber_check"],
        }
        for row in audit
        if "dual_caliber_check" in row
    ]
    by_type = {
        event_type: [
            row for row in checkpoints if row["type"] == event_type
        ]
        for event_type in {
            row["type"] for row in checkpoints
        }
    }
    return {
        "checkpoint_count": len(checkpoints),
        "checkpoints": checkpoints,
        "by_event_type": by_type,
        "final_dual_caliber_check": {
            "consistent": comparison["consistent"],
            "mismatch_count": comparison["mismatch_count"],
            "first_divergence": comparison["first_divergence"],
            "mirrorable_match": comparison["mirrorable_match"],
            "deferred_match": comparison["deferred_match"],
            "forbidden_match": comparison["forbidden_match"],
            "first_blocking_dependency_match": comparison[
                "first_blocking_dependency_match"
            ],
        },
        "all_checkpoints_consistent": all(
            row["consistent"] for row in checkpoints
        )
        and comparison["consistent"],
    }


def run_sample(
    sample_dir: Path,
    output_dir: Path,
    command: str | None = None,
) -> dict[str, Any]:
    manifest, topology, policies, state_data, events_data, sample_meta = (
        load_sample(sample_dir)
    )
    initial_state = state_from_sample(
        topology, policies, manifest, state_data
    )
    events = events_data["events"]

    incremental, audit, final_state = run_incremental(initial_state, events)
    full_state = replay_events(initial_state, events)
    full = compute_plan(full_state)
    comparison = compare_plans(incremental, full)
    initial_plan = compute_plan(initial_state)

    boundary_checks = _boundary_checks(
        sample_meta, incremental, comparison
    )
    all_boundaries_passed = all(
        row["passed"] for row in boundary_checks
    )
    dual_review = _dual_review(audit, comparison)

    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema": "artifact-kernel-summary/v1",
        "kernel_version": __version__,
        "sample_id": sample_meta["sample_id"],
        "seed": sample_meta["seed"],
        "command": command or " ".join(sys.argv),
        "sample_dir": str(sample_dir),
        "event_count": len(events),
        "final_event_seq": final_state.event_seq,
        "decision_count": incremental["decision_count"],
        "decision_counts": incremental["summary"]["counts"],
        "per_channel_counts": incremental["summary"]["per_channel"],
        "incremental_vs_full_consistent": comparison["consistent"],
        "first_divergence": comparison["first_divergence"],
        "ledger_conserved": incremental["ledger"]["conserved"],
        "cleanup_consistent": incremental["cleanup"]["consistency_audit"][
            "consistent"
        ],
        "all_dual_checkpoints_consistent": dual_review[
            "all_checkpoints_consistent"
        ],
        "boundary_checks": boundary_checks,
        "all_boundaries_passed": all_boundaries_passed,
        "repo_cycles": incremental["topology"]["cycles"],
        "artifact_dependency_cycles": incremental["dependency_graph"][
            "cycles"
        ],
        "business_codes": incremental["business_codes"],
        "deferred_total_bytes": incremental["deferred"][
            "deferred_total_bytes"
        ],
        "mirror_bytes": incremental["ledger"]["totals"]["mirror_bytes"],
        "batch_count": incremental["batch_count"],
        "cleanup_candidate_count": incremental["cleanup"][
            "candidate_count"
        ],
        "file_guide": OUTPUT_DESCRIPTIONS,
        "acceptance": {
            "incremental_equals_full": comparison["consistent"],
            "deferred_and_forbidden_match": comparison["deferred_match"]
            and comparison["forbidden_match"],
            "first_blocking_dependency_match": comparison[
                "first_blocking_dependency_match"
            ],
            "ledger_match": comparison["ledger_match"],
            "cleanup_match": comparison["cleanup_match"],
            "boundary_samples_passed": all_boundaries_passed,
        },
    }

    policy_report = {
        "schema": "normalized-channel-policies/v1",
        "version_count": len(incremental["policy"]["catalogue"]),
        "final_active_documents": incremental["policy"][
            "active_documents"
        ],
        "inactive_documents": incremental["policy"][
            "inactive_documents"
        ],
        "catalogue": incremental["policy"]["catalogue"],
        "catalogue_rules": incremental["policy"]["catalogue_rules"],
        "effective_rules": incremental["policy"]["effective_rules"],
        "overridden_rules": incremental["policy"]["overridden_rules"],
        "normalization_digest": incremental["policy"][
            "normalization_digest"
        ],
        "initial_active_documents": initial_plan["policy"][
            "active_documents"
        ],
        "policy_transition_events": [
            {
                "seq": row["seq"],
                "type": row["type"],
                "active_documents": row["event"].get("active_documents"),
            }
            for row in audit
            if row["type"].startswith("policy_")
        ],
    }

    topology_report = {
        "schema": "artifact-mirror-topology-report/v1",
        "final": incremental["topology"],
        "initial": initial_plan["topology"],
        "final_dependency_graph": incremental["dependency_graph"],
        "initial_dependency_graph": initial_plan["dependency_graph"],
        "topology_events": [
            row["event"]
            for row in audit
            if row["type"] == "topology_change"
        ],
        "business_codes": incremental["business_codes"],
    }

    batches_report = {
        "schema": "mirror-batches/v1",
        "batches": incremental["batches"],
        "batch_count": incremental["batch_count"],
        "batch_diagnostics": incremental["batch_diagnostics"],
        "deferred": incremental["deferred"],
        "constraints": {
            "dependency_before_dependent": not any(
                row["code"] == "BATCH_DEPENDENCY_ORDER_VIOLATION"
                for row in incremental["batch_diagnostics"]
            ),
            "batches_within_bandwidth": all(
                batch["total_bytes"] <= batch["bandwidth_limit_bytes"]
                for batch in incremental["batches"]
            ),
            "batch_bandwidth_bytes": {
                channel_id: final_state.channels[
                    channel_id
                ].batch_bandwidth_bytes
                for channel_id in final_state.channel_order
            },
            "disk_quota_bytes": {
                channel_id: final_state.channels[
                    channel_id
                ].disk_quota_bytes
                for channel_id in final_state.channel_order
            },
        },
    }

    ledger_report = {
        "schema": "channel-ledger/v1",
        "incremental": incremental["ledger"],
        "full_baseline": full["ledger"],
        "incremental_equals_full": comparison["ledger_match"],
    }
    cleanup_report = {
        "schema": "orphan-cleanup/v1",
        "incremental": incremental["cleanup"],
        "full_baseline": full["cleanup"],
        "incremental_equals_full": comparison["cleanup_match"],
    }

    write_json(output_dir / "summary.json", summary)
    write_json(output_dir / "decisions.json", incremental["decisions"])
    write_json(output_dir / "policies.normalized.json", policy_report)
    write_json(output_dir / "topology.json", topology_report)
    write_json(output_dir / "batches.json", batches_report)
    write_json(output_dir / "incremental.json", incremental)
    write_json(output_dir / "full-baseline.json", full)
    write_json(output_dir / "comparison.json", comparison)
    write_json(output_dir / "ledger.json", ledger_report)
    write_json(output_dir / "cleanup.json", cleanup_report)
    write_json(output_dir / "dual-review.json", dual_review)

    decision_columns = [
        "channel",
        "artifact_id",
        "coordinate",
        "version",
        "decision",
        "decision_label",
        "reason_code",
        "needs_write",
        "action",
        "first_blocking_dependency",
        "root_blocking_cause",
        "fingerprint",
        "result_fingerprint",
        "size_bytes",
        "transfer_bytes",
        "disk_delta_bytes",
        "quota_before_bytes",
        "quota_projected_bytes",
        "quota_after_bytes",
        "batch_id",
        "event_seq",
    ]
    write_text(
        output_dir / "decisions.csv",
        _csv_text(incremental["decisions"], decision_columns),
    )
    write_text(
        output_dir / "deferred.csv",
        _csv_text(
            incremental["deferred"]["items"],
            [
                "channel",
                "artifact_id",
                "coordinate",
                "version",
                "size_bytes",
                "transfer_bytes",
                "reason_code",
                "quota_before_bytes",
                "quota_projected_bytes",
                "event_seq",
            ],
        ),
    )
    write_text(
        output_dir / "cleanup.csv",
        _csv_text(
            [
                {
                    **row,
                    "missing_dependency_chain": canonical_json(
                        row["missing_dependency_chain"]
                    ),
                }
                for row in incremental["cleanup"]["candidates"]
            ],
            [
                "artifact_id",
                "coordinate",
                "version",
                "size_bytes",
                "reason_code",
                "missing_dependency_chain",
                "event_seq",
            ],
        ),
    )
    batch_rows = [
        {
            "batch_id": batch["batch_id"],
            "channel": batch["channel"],
            "batch_number": batch["batch_number"],
            "batch_total_bytes": batch["total_bytes"],
            "bandwidth_limit_bytes": batch["bandwidth_limit_bytes"],
            "artifact_id": item["artifact_id"],
            "artifact_bytes": item["size_bytes"],
            "action": item["action"],
            "event_seq": item["event_seq"],
        }
        for batch in incremental["batches"]
        for item in batch["items"]
    ]
    write_text(
        output_dir / "batches.csv",
        _csv_text(
            batch_rows,
            [
                "batch_id",
                "channel",
                "batch_number",
                "batch_total_bytes",
                "bandwidth_limit_bytes",
                "artifact_id",
                "artifact_bytes",
                "action",
                "event_seq",
            ],
        ),
    )

    output_manifest = {
        "schema": "artifact-kernel-run-manifest/v1",
        "kernel_version": __version__,
        "sample_id": sample_meta["sample_id"],
        "command": command or " ".join(sys.argv),
        "sample_files": {
            filename: {
                "sha256": sha256_file(sample_dir / filename),
            }
            for filename in (
                "manifest.json",
                "topology.json",
                "policies.json",
                "state.json",
                "events.json",
                "sample.json",
            )
        },
        "sample_content_digest": sample_meta["content_digest"],
        "run_digest": sha256_value(
            {
                "sample_content_digest": sample_meta["content_digest"],
                "incremental_plan_digest": incremental["plan_digest"],
                "full_plan_digest": full["plan_digest"],
                "comparison_consistent": comparison["consistent"],
            }
        ),
        "outputs": {
            filename: {
                "description": description,
                "sha256": sha256_file(output_dir / filename),
            }
            for filename, description in OUTPUT_DESCRIPTIONS.items()
        },
    }
    write_json(output_dir / "run-manifest.json", output_manifest)
    return {
        "summary": summary,
        "comparison": comparison,
        "incremental": incremental,
        "full": full,
        "output_dir": output_dir,
    }
