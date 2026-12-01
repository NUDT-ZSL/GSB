"""Incremental shard-scoped recomputation and full-vs-local comparison."""

from __future__ import annotations

import copy
from pathlib import Path

from .comparison import compare_shard_results, first_difference
from .io_utils import read_json, read_jsonl
from .model import Dataset
from .pipeline import (
    analyze_dataset,
    build_attribution_chain,
    build_hot_ranking,
    build_node_accounts,
    classify_failures,
    compute_shard_metrics,
    normalize_records,
)


def clone_dataset_with_overlays(dataset: Dataset, mutation: dict) -> Dataset:
    cloned = Dataset(
        events=dataset.events,
        shards=copy.deepcopy(dataset.shards),
        jobs=copy.deepcopy(dataset.jobs),
        nodes=copy.deepcopy(dataset.nodes),
        data_dir=dataset.data_dir,
        seed=dataset.seed,
    )
    for node_id, changes in (mutation.get("node_overlays") or {}).items():
        cloned.nodes.setdefault(str(node_id), {"node_id": str(node_id)})
        cloned.nodes[str(node_id)].update(copy.deepcopy(changes))
    for job_id, changes in (mutation.get("job_overlays") or {}).items():
        cloned.jobs.setdefault(str(job_id), {"job_id": str(job_id)})
        cloned.jobs[str(job_id)].update(copy.deepcopy(changes))
    return cloned


def affected_shards_for_new_events(added_records: list[dict]) -> list[str]:
    return sorted(
        {
            str(record["event"].get("shard_id"))
            for record in added_records
            if record["event"].get("shard_id") is not None
        }
    )


def affected_shards_for_job_overlays(dataset: Dataset, job_overlays: dict) -> list[str]:
    changed_jobs = {str(job_id) for job_id in job_overlays}
    return sorted(
        {
            str(record["event"].get("shard_id"))
            for record in dataset.events
            if str(record["event"].get("job_id")) in changed_jobs
            and record["event"].get("shard_id") is not None
        }
    )


def affected_shards_for_node_overlays(base_result: dict, node_overlays: dict) -> list[str]:
    changed_nodes = {str(node_id) for node_id in node_overlays}
    return sorted(
        {
            str(failure["shard_id"])
            for failure in base_result.get("failure_classifications", [])
            if str(failure.get("node_id")) in changed_nodes
        }
    )


def build_incremental_view(
    base_result: dict,
    full_dataset: Dataset,
    affected_shard_ids: list[str],
    extra_touched_nodes: set[str] | None = None,
) -> dict:
    """Recompute only affected shard bundles while reusing base unaffected data."""
    affected = {str(shard_id) for shard_id in affected_shard_ids}

    scoped_records = [
        record
        for record in full_dataset.events
        if str(record["event"].get("shard_id")) in affected
    ]
    recomputed_normalized, recomputed_issues = normalize_records(
        scoped_records, full_dataset.shards, full_dataset.jobs, full_dataset.nodes
    )
    affected_shard_docs = {
        shard_id: full_dataset.shards[shard_id]
        for shard_id in affected
        if shard_id in full_dataset.shards
    }
    recomputed_metrics = compute_shard_metrics(recomputed_normalized, affected_shard_docs)

    incremental_metrics = {
        metric["shard_id"]: copy.deepcopy(metric)
        for metric in base_result["shard_metrics"]
    }
    incremental_metrics.update(recomputed_metrics)
    incremental_hot_ranking = build_hot_ranking(incremental_metrics)
    incremental_shard_metrics = sorted(
        incremental_metrics.values(), key=lambda metric: metric["shard_id"]
    )

    incremental_normalized = [
        event
        for event in base_result["normalized_events"]
        if event["shard_id"] not in affected
    ] + recomputed_normalized

    incremental_failures = [
        copy.deepcopy(failure)
        for failure in base_result["failure_classifications"]
        if failure["shard_id"] not in affected
    ]
    context_failures = classify_failures(incremental_normalized, full_dataset.nodes)
    incremental_failures.extend(
        failure for failure in context_failures if failure["shard_id"] in affected
    )
    incremental_failures.sort(
        key=lambda failure: (
            failure.get("failure_time_epoch") or 0.0,
            int(failure["source_seq"]),
        )
    )

    incremental_chain = [
        copy.deepcopy(chain_item)
        for chain_item in base_result["attribution_chain"]
        if chain_item["shard_id"] not in affected
    ]
    incremental_chain.extend(build_attribution_chain(recomputed_normalized))
    incremental_chain.sort(
        key=lambda item: (item["shard_id"], item["job_id"], item["node_id"])
    )

    touched_nodes = {str(node_id) for node_id in (extra_touched_nodes or set())}
    for event in recomputed_normalized:
        if event.get("attribution_status") == "ATTRIBUTED" and event.get("node_id"):
            touched_nodes.add(str(event["node_id"]))
    for chain_item in base_result["attribution_chain"]:
        if chain_item["shard_id"] in affected and chain_item.get("node_id"):
            touched_nodes.add(str(chain_item["node_id"]))

    updated_node_accounts = build_node_accounts(
        incremental_normalized, full_dataset.nodes, only_nodes=touched_nodes
    )
    incremental_node_accounts = [
        copy.deepcopy(account)
        for account in base_result["node_accounts"]
        if account["node_id"] not in touched_nodes
    ]
    incremental_node_accounts.extend(updated_node_accounts)
    incremental_node_accounts.sort(key=lambda account: account["node_id"])

    incremental_issues = [
        copy.deepcopy(issue)
        for issue in base_result["attribution_issues"]
        if issue["shard_id"] not in affected
    ]
    incremental_issues.extend(recomputed_issues)
    incremental_issues.sort(key=lambda issue: (issue["source_seq"], issue["event_id"]))
    for index, issue in enumerate(incremental_issues, start=1):
        issue["issue_id"] = f"ISSUE-{index:05d}"

    return {
        "schema_version": "1.0.0",
        "incremental_scope": {
            "affected_shard_ids": sorted(affected),
            "recomputed_shard_count": len(affected),
            "recomputed_source_record_count": len(scoped_records),
            "touched_node_ids": sorted(touched_nodes),
            "note": "Unaffected shard aggregates are reused; node context is retained for failure adjacency and load.",
        },
        "shard_metrics": incremental_shard_metrics,
        "hot_ranking": incremental_hot_ranking,
        "attribution_chain": incremental_chain,
        "node_accounts": incremental_node_accounts,
        "failure_classifications": incremental_failures,
        "attribution_issues": incremental_issues,
    }


def run_new_events_scenario(
    data_dir: Path, base_dataset: Dataset, base_result: dict
) -> dict:
    update_path = data_dir / "updates" / "new_events_001.jsonl"
    update_records = read_jsonl(update_path, source_name="updates/new_events_001.jsonl")
    offset = len(base_dataset.events)
    added_records = []
    for record in update_records:
        record["source_seq"] = offset + int(record["source_seq"])
        added_records.append(record)

    full_dataset = Dataset(
        events=base_dataset.events + added_records,
        shards=base_dataset.shards,
        jobs=base_dataset.jobs,
        nodes=base_dataset.nodes,
        data_dir=base_dataset.data_dir,
        seed=base_dataset.seed,
    )
    full_result = analyze_dataset(full_dataset)
    affected = affected_shards_for_new_events(added_records)
    local_result = build_incremental_view(base_result, full_dataset, affected)
    comparison = compare_shard_results(full_result, local_result)
    issue_difference = first_difference(
        full_result["attribution_issues"], local_result["attribution_issues"]
    )
    node_difference = first_difference(
        full_result["node_accounts"], local_result["node_accounts"]
    )

    return {
        "scenario_id": "append-new-events",
        "kind": "new_access_events",
        "description": "追加 120 条新增访问事件，仅重算事件涉及分片。",
        "change": {
            "added_event_file": "data/updates/new_events_001.jsonl",
            "added_event_count": len(added_records),
        },
        "affected_shard_ids": affected,
        "full_result_summary": full_result["summary"],
        "local_scope": local_result["incremental_scope"],
        "shard_comparison": comparison,
        "attribution_issues_match": issue_difference is None,
        "attribution_issue_first_difference": issue_difference,
        "node_accounts_match": node_difference is None,
        "node_account_first_difference": node_difference,
        "all_match": comparison["no_divergence"]
        and issue_difference is None
        and node_difference is None,
    }


def run_mutation_scenario(
    data_dir: Path,
    base_dataset: Dataset,
    base_result: dict,
    mutation_filename: str,
) -> dict:
    mutation_path = data_dir / "updates" / mutation_filename
    mutation = read_json(mutation_path)
    full_dataset = clone_dataset_with_overlays(base_dataset, mutation)
    full_result = analyze_dataset(full_dataset)

    affected = set(
        affected_shards_for_job_overlays(
            base_dataset, mutation.get("job_overlays") or {}
        )
    )
    affected.update(
        affected_shards_for_node_overlays(
            base_result, mutation.get("node_overlays") or {}
        )
    )
    extra_nodes = set((mutation.get("node_overlays") or {}).keys())
    local_result = build_incremental_view(
        base_result, full_dataset, sorted(affected), extra_touched_nodes=extra_nodes
    )
    comparison = compare_shard_results(full_result, local_result)
    issue_difference = first_difference(
        full_result["attribution_issues"], local_result["attribution_issues"]
    )
    node_difference = first_difference(
        full_result["node_accounts"], local_result["node_accounts"]
    )

    expected_affected = set(mutation.get("expected_affected_shard_ids") or [])
    return {
        "scenario_id": mutation.get("scenario_id", mutation_filename),
        "kind": mutation.get("kind", "mutation"),
        "description": mutation.get("description", mutation_filename),
        "mutation_file": f"data/updates/{mutation_filename}",
        "mutation": mutation,
        "affected_shard_ids": sorted(affected),
        "expected_affected_shard_ids": sorted(expected_affected),
        "expected_scope_match": affected == expected_affected,
        "full_result_summary": full_result["summary"],
        "local_scope": local_result["incremental_scope"],
        "shard_comparison": comparison,
        "attribution_issues_match": issue_difference is None,
        "attribution_issue_first_difference": issue_difference,
        "node_accounts_match": node_difference is None,
        "node_account_first_difference": node_difference,
        "all_match": comparison["no_divergence"]
        and issue_difference is None
        and node_difference is None
        and affected == expected_affected,
    }


def run_all_scenarios(
    data_dir: str | Path, base_dataset: Dataset | None = None, base_result: dict | None = None
) -> dict:
    data_path = Path(data_dir)
    if base_dataset is None:
        from .io_utils import load_dataset

        base_dataset = load_dataset(data_path / "input")
    if base_result is None:
        base_result = analyze_dataset(base_dataset)

    scenarios = [
        run_new_events_scenario(data_path, base_dataset, base_result),
        run_mutation_scenario(
            data_path, base_dataset, base_result, "mutation_capacity.json"
        ),
        run_mutation_scenario(
            data_path, base_dataset, base_result, "mutation_job_reassign.json"
        ),
    ]
    return {
        "schema_version": "1.0.0",
        "generated_by": "pathology_kernel.incremental",
        "scenario_count": len(scenarios),
        "all_scenarios_match": all(scenario["all_match"] for scenario in scenarios),
        "scenarios": scenarios,
    }
