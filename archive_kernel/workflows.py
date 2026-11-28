from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Iterable

from .accounting import ExchangeLedger
from .engine import (
    IncrementalQueryExecution,
    QueryExecution,
    compare_results,
    execute_full,
    execute_incremental,
    oracle_execute,
    validate_distributed_against_oracle,
)
from .errors import KernelError
from .generator import build_default_spec, generate_dataset
from .model import Catalog, load_catalog
from .planner import AnalysisPlan, QueryPlan, build_plan
from .spec import AnalysisSpec, load_spec
from .util import read_json, sha256_json, write_json, write_jsonl


def _query_ids(plan: AnalysisPlan) -> list[str]:
    return sorted(plan.queries)


def _plan_contract(plan: AnalysisPlan) -> dict[str, Any]:
    return {
        "nodes": plan.spec.nodes,
        "partitioning": {
            table: {
                "key": config.key,
                "function": config.function,
                "namespace": config.namespace,
                "offset": config.offset,
                "digest_bytes": config.digest_bytes,
            }
            for table, config in sorted(plan.partition_manager.configs.items())
        },
        "queries": {
            query_id: {
                "strategy": query_plan.strategy,
                "broadcast_side": query_plan.broadcast_side,
                "join_columns": list(query_plan.join_columns),
            }
            for query_id, query_plan in sorted(plan.queries.items())
        },
    }


def _labeled_differences(
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
    query_plan: QueryPlan,
    left_label: str,
    right_label: str,
) -> list[dict[str, Any]]:
    return [
        {
            "group": item["group"],
            left_label: item["left"],
            right_label: item["right"],
        }
        for item in compare_results(left, right, query_plan.query)
    ]


def _write_query_results(
    directory: Path,
    results: dict[str, list[dict[str, Any]]],
) -> None:
    for query_id, rows in results.items():
        write_json(directory / f"{query_id}.json", rows)


def _write_partials(
    directory: Path,
    executions: dict[str, QueryExecution | IncrementalQueryExecution],
) -> None:
    for query_id, execution in executions.items():
        for node, partial in sorted(execution.partials.items()):
            write_json(directory / query_id / f"node_{node}.json", partial)


def _write_ledger_artifacts(
    directory: Path,
    ledger: ExchangeLedger,
    version: str,
    *,
    query_ids: Iterable[str],
    node_count: int,
) -> dict[str, str]:
    write_json(directory / "exchange_ledger.json", ledger.aggregate_entries(version))
    write_jsonl(directory / "exchange_rows.jsonl", ledger.jsonl_rows(version))
    write_json(
        directory / "accounting_summary.json",
        ledger.summary(version, query_ids=query_ids, node_count=node_count),
    )
    return {
        "exchange_ledger": "exchange_ledger.json",
        "exchange_rows": "exchange_rows.jsonl",
        "accounting_summary": "accounting_summary.json",
    }


def _full_report(
    *,
    catalog: Catalog,
    spec: AnalysisSpec,
    plan: AnalysisPlan,
    executions: dict[str, QueryExecution],
    ledger: ExchangeLedger,
    version: str,
    oracle_checks: dict[str, Any],
) -> dict[str, Any]:
    query_ids = _query_ids(plan)
    accounting = ledger.summary(
        version,
        query_ids=query_ids,
        node_count=spec.nodes,
    )
    return {
        "format_version": 1,
        "mode": "full",
        "verified": all(check["matches"] for check in oracle_checks.values()),
        "spec": {
            "name": spec.name,
            "path": spec.path,
            "nodes": spec.nodes,
            "seed": spec.seed,
        },
        "data": catalog.manifest(),
        "plan": plan.to_dict(),
        "results": {
            query_id: execution.result
            for query_id, execution in executions.items()
        },
        "partial_digests": {
            query_id: execution.partial_digests()
            for query_id, execution in executions.items()
        },
        "accounting": accounting,
        "oracle_checks": oracle_checks,
        "artifacts": {
            "plan": "plan.json",
            "results": "results/",
            "partials": "partials/",
            "exchange_ledger": "exchange_ledger.json",
            "exchange_rows": "exchange_rows.jsonl",
            "accounting_summary": "accounting_summary.json",
        },
    }


def _write_full_artifacts(
    output_directory: Path,
    report: dict[str, Any],
    executions: dict[str, QueryExecution],
    ledger: ExchangeLedger,
    version: str,
    *,
    query_ids: Iterable[str],
    node_count: int,
) -> None:
    output_directory.mkdir(parents=True, exist_ok=True)
    write_json(output_directory / "plan.json", report["plan"])
    _write_query_results(
        output_directory / "results",
        {query_id: execution.result for query_id, execution in executions.items()},
    )
    _write_partials(output_directory / "partials", executions)
    ledger_paths = _write_ledger_artifacts(
        output_directory,
        ledger,
        version,
        query_ids=query_ids,
        node_count=node_count,
    )
    report["artifacts"].update(ledger_paths)
    write_json(output_directory / "report.json", report)


def run_full_analysis(
    data_directory: str | Path,
    spec_path: str | Path,
    output_directory: str | Path,
    *,
    version: int | None = None,
    nodes_override: int | None = None,
) -> dict[str, Any]:
    catalog, _batches, _manifest = load_catalog(data_directory, version=version)
    spec = load_spec(spec_path, nodes_override=nodes_override)
    plan = build_plan(catalog, spec)
    ledger = ExchangeLedger()
    executions = execute_full(plan, catalog, ledger, "full")
    oracle_checks = validate_distributed_against_oracle(catalog, plan, executions)
    report = _full_report(
        catalog=catalog,
        spec=spec,
        plan=plan,
        executions=executions,
        ledger=ledger,
        version="full",
        oracle_checks=oracle_checks,
    )
    output = Path(output_directory)
    _write_full_artifacts(
        output,
        report,
        executions,
        ledger,
        "full",
        query_ids=_query_ids(plan),
        node_count=spec.nodes,
    )
    failures = {
        query_id: check
        for query_id, check in oracle_checks.items()
        if not check["matches"]
    }
    if failures:
        raise KernelError(
            "E_ORACLE_MISMATCH",
            "distributed full results differ from the independent single-process oracle",
            query=",".join(sorted(failures)),
            field="results",
            details={
                "report": str(output / "report.json"),
                "differences": failures,
            },
        )
    return report


def _batch_metadata(batch: dict[str, Any]) -> dict[str, Any]:
    return {
        "batch_id": str(batch.get("batch_id", "")),
        "logical_time": batch.get("logical_time"),
        "sequence": batch.get("sequence"),
        "case_rows": len(batch.get("cases", batch.get("case_files", []))),
        "file_rows": len(batch.get("files", batch.get("documents", []))),
        "sha256": sha256_json(batch),
    }


def _load_manifest_batches(
    data_directory: Path,
    manifest: dict[str, Any],
    baseline_version: int,
) -> list[dict[str, Any]]:
    entries = manifest.get("batches", [])
    if baseline_version > len(entries):
        raise KernelError(
            "E_INCREMENTAL_STATE",
            f"baseline version {baseline_version} exceeds {len(entries)} available batches",
            field="baseline_version",
        )
    batches: list[dict[str, Any]] = []
    for entry in entries[baseline_version:]:
        file_name = entry["file"] if isinstance(entry, dict) else str(entry)
        path = data_directory / file_name
        try:
            batches.append(read_json(path))
        except (OSError, ValueError) as exc:
            raise KernelError(
                "E_BATCH_JSON",
                f"cannot read manifest batch '{path}': {exc}",
                query=f"batch:{path.stem}",
                field="batch",
            ) from exc
    return batches


def _load_explicit_batches(files: Iterable[str | Path]) -> list[dict[str, Any]]:
    batches: list[dict[str, Any]] = []
    for file_name in files:
        path = Path(file_name)
        if not path.is_absolute():
            path = Path.cwd() / path
        try:
            batches.append(read_json(path))
        except (OSError, ValueError) as exc:
            raise KernelError(
                "E_BATCH_JSON",
                f"cannot read batch '{path}': {exc}",
                query=f"batch:{path.stem}",
                field="batch",
            ) from exc
    return batches


def _incremental_query_audit(
    execution: IncrementalQueryExecution,
    incremental_summary: dict[str, Any],
    full_summary: dict[str, Any],
) -> dict[str, Any]:
    query_id = execution.query_id
    incremental_query = incremental_summary["queries"].get(query_id, {})
    full_query = full_summary["queries"].get(query_id, {})
    incremental_units = incremental_query.get("repartition_units", 0)
    full_units = full_query.get("repartition_units", 0)
    return {
        **execution.to_audit(),
        "repartition_units_incremental": incremental_units,
        "repartition_units_full_recompute": full_units,
        "repartition_not_increased": incremental_units <= full_units,
        "repartition_reduced": incremental_units < full_units,
        "incremental_bottleneck": incremental_query.get("bottleneck"),
        "full_recompute_bottleneck": full_query.get("bottleneck"),
    }


def run_incremental_analysis(
    data_directory: str | Path,
    spec_path: str | Path,
    output_directory: str | Path,
    *,
    baseline_version: int = 0,
    batch_files: Iterable[str | Path] | None = None,
    nodes_override: int | None = None,
) -> dict[str, Any]:
    data_root = Path(data_directory)
    baseline_catalog, _selected, manifest = load_catalog(
        data_root,
        version=baseline_version,
    )
    spec = load_spec(spec_path, nodes_override=nodes_override)
    base_plan = build_plan(baseline_catalog, spec)
    query_ids = _query_ids(base_plan)

    baseline_ledger = ExchangeLedger()
    baseline_executions = execute_full(
        base_plan,
        baseline_catalog,
        baseline_ledger,
        "baseline",
    )
    baseline_oracle = validate_distributed_against_oracle(
        baseline_catalog,
        base_plan,
        baseline_executions,
    )
    baseline_summary = baseline_ledger.summary(
        "baseline",
        query_ids=query_ids,
        node_count=spec.nodes,
    )

    if batch_files is not None:
        batches = _load_explicit_batches(batch_files)
    else:
        batches = _load_manifest_batches(data_root, manifest, baseline_version)

    catalog = baseline_catalog
    previous_plan = base_plan
    previous_executions: dict[
        str, QueryExecution | IncrementalQueryExecution
    ] = dict(baseline_executions)
    incremental_ledger = ExchangeLedger()
    versions: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    latest_executions = baseline_executions
    latest_plan = base_plan

    for offset, batch in enumerate(batches, start=1):
        catalog.append_batch(batch)
        version_label = f"v{baseline_version + offset:03d}"
        current_plan = build_plan(catalog, spec)
        if _plan_contract(current_plan) != _plan_contract(previous_plan):
            raise KernelError(
                "E_INCREMENTAL_PLAN_CHANGED",
                "join strategy or partitioning changed after an append; materialized partials are incompatible",
                query=",".join(query_ids),
                field="join.strategy",
                details={
                    "previous": _plan_contract(previous_plan),
                    "current": _plan_contract(current_plan),
                },
            )

        incremental_executions = execute_incremental(
            current_plan,
            catalog,
            incremental_ledger,
            version_label,
            previous_executions,
            batch,
        )
        full_ledger = ExchangeLedger()
        full_version = f"full-{version_label}"
        full_executions = execute_full(
            current_plan,
            catalog,
            full_ledger,
            full_version,
        )
        incremental_summary = incremental_ledger.summary(
            version_label,
            query_ids=query_ids,
            node_count=spec.nodes,
        )
        full_summary = full_ledger.summary(
            full_version,
            query_ids=query_ids,
            node_count=spec.nodes,
        )

        query_checks: dict[str, Any] = {}
        oracle_checks: dict[str, Any] = {}
        affected_checks: dict[str, Any] = {}
        for query_id, plan in current_plan.queries.items():
            incremental_execution = incremental_executions[query_id]
            full_execution = full_executions[query_id]
            differences = _labeled_differences(
                incremental_execution.result,
                full_execution.result,
                plan,
                "incremental",
                "full",
            )
            oracle = oracle_execute(catalog, plan.query)
            full_vs_oracle = _labeled_differences(
                full_execution.result,
                oracle,
                plan,
                "full",
                "oracle",
            )
            incremental_vs_oracle = _labeled_differences(
                incremental_execution.result,
                oracle,
                plan,
                "incremental",
                "oracle",
            )
            audit = _incremental_query_audit(
                incremental_execution,
                incremental_summary,
                full_summary,
            )
            query_checks[query_id] = {
                "matches": not differences,
                "differences": differences,
                "result_rows": len(incremental_execution.result),
                "reused_partial_nodes": len(incremental_execution.reused_nodes),
                "recomputed_partial_nodes": len(incremental_execution.recomputed_nodes),
                "partition_audit": audit,
            }
            oracle_checks[query_id] = {
                "full_matches_oracle": not full_vs_oracle,
                "full_vs_oracle_differences": full_vs_oracle,
                "incremental_matches_oracle": not incremental_vs_oracle,
                "incremental_vs_oracle_differences": incremental_vs_oracle,
            }
            affected_checks[query_id] = {
                "derived": incremental_execution.derived_affected,
                "recomputed": incremental_execution.recomputed_nodes,
                "match": incremental_execution.affected_match,
            }
            if differences:
                failures.append(
                    {
                        "kind": "incremental_vs_full",
                        "version": version_label,
                        "query": query_id,
                        "differences": differences,
                    }
                )
            if full_vs_oracle:
                failures.append(
                    {
                        "kind": "full_vs_oracle",
                        "version": version_label,
                        "query": query_id,
                        "differences": full_vs_oracle,
                    }
                )
            if not incremental_execution.affected_match:
                failures.append(
                    {
                        "kind": "affected_partition_set",
                        "version": version_label,
                        "query": query_id,
                        "derived": incremental_execution.derived_affected,
                        "recomputed": incremental_execution.recomputed_nodes,
                    }
                )

        incremental_total_units = incremental_summary["repartition_count"]
        full_total_units = full_summary["repartition_count"]
        accounting_reduction = {
            "incremental_repartition_units": incremental_total_units,
            "full_recompute_repartition_units": full_total_units,
            "not_increased": incremental_total_units <= full_total_units,
            "reduced": incremental_total_units < full_total_units,
            "exchange_byte_ratio": (
                incremental_summary["total_exchange_bytes"]
                / full_summary["total_exchange_bytes"]
                if full_summary["total_exchange_bytes"]
                else 1.0
            ),
        }

        versions.append(
            {
                "version": version_label,
                "batch": _batch_metadata(batch),
                "catalog": catalog.manifest(),
                "plan": current_plan.to_dict(),
                "affected_partitions": affected_checks,
                "results": {
                    query_id: execution.result
                    for query_id, execution in incremental_executions.items()
                },
                "incremental_vs_full_checks": query_checks,
                "oracle_checks": oracle_checks,
                "accounting": incremental_summary,
                "full_recompute_accounting": full_summary,
                "accounting_reduction": accounting_reduction,
                "full_recompute_results": {
                    query_id: execution.result
                    for query_id, execution in full_executions.items()
                },
                "full_recompute_partial_digests": {
                    query_id: execution.partial_digests()
                    for query_id, execution in full_executions.items()
                },
                "incremental_partial_digests": {
                    query_id: {
                        str(node): sha256_json(partial)
                        for node, partial in sorted(execution.partials.items())
                    }
                    for query_id, execution in incremental_executions.items()
                },
            }
        )
        previous_plan = current_plan
        previous_executions = dict(incremental_executions)
        latest_executions = incremental_executions
        latest_plan = current_plan

    latest_summary = (
        incremental_ledger.summary(
            versions[-1]["version"],
            query_ids=query_ids,
            node_count=spec.nodes,
        )
        if versions
        else baseline_summary
    )
    report = {
        "format_version": 1,
        "mode": "incremental",
        "verified": not failures,
        "spec": {
            "name": spec.name,
            "path": spec.path,
            "nodes": spec.nodes,
            "seed": spec.seed,
        },
        "baseline": {
            "version": baseline_version,
            "catalog": baseline_catalog.manifest(),
            "plan": base_plan.to_dict(),
            "results": {
                query_id: execution.result
                for query_id, execution in baseline_executions.items()
            },
            "oracle_checks": baseline_oracle,
            "accounting": baseline_summary,
        },
        "versions": versions,
        "latest_results": {
            query_id: execution.result
            for query_id, execution in latest_executions.items()
        },
        "latest_accounting": latest_summary,
        "latest_plan": latest_plan.to_dict(),
        "failures": failures,
        "artifacts": {
            "plan": "latest/plan.json",
            "baseline": "baseline/",
            "versions": "versions/",
            "latest": "latest/",
            "exchange_ledger": "exchange_ledger.json",
            "exchange_rows": "exchange_rows.jsonl",
        },
    }
    output = Path(output_directory)
    _write_incremental_artifacts(
        output,
        report,
        baseline_executions,
        latest_executions,
        incremental_ledger,
        versions,
        query_ids=query_ids,
        node_count=spec.nodes,
    )
    if failures:
        first = failures[0]
        raise KernelError(
            "E_INCREMENTAL_MISMATCH",
            "incremental verification failed; see readable group differences in the report",
            query=str(first.get("query")),
            field=str(first.get("kind")),
            details={
                "report": str(output / "report.json"),
                "failures": failures,
            },
        )
    return report


def _write_incremental_artifacts(
    output: Path,
    report: dict[str, Any],
    baseline_executions: dict[str, QueryExecution],
    latest_executions: dict[str, QueryExecution | IncrementalQueryExecution],
    ledger: ExchangeLedger,
    versions: list[dict[str, Any]],
    *,
    query_ids: Iterable[str],
    node_count: int,
) -> None:
    output.mkdir(parents=True, exist_ok=True)
    baseline_dir = output / "baseline"
    write_json(baseline_dir / "plan.json", report["baseline"]["plan"])
    _write_query_results(
        baseline_dir / "results",
        {
            query_id: execution.result
            for query_id, execution in baseline_executions.items()
        },
    )
    _write_partials(baseline_dir / "partials", baseline_executions)

    for version in versions:
        version_dir = output / "versions" / version["version"]
        write_json(version_dir / "plan.json", version["plan"])
        _write_query_results(version_dir / "incremental_results", version["results"])
        _write_query_results(
            version_dir / "full_recompute_results",
            version["full_recompute_results"],
        )
        write_json(
            version_dir / "accounting.json",
            version["accounting"],
        )
        write_json(
            version_dir / "full_recompute_accounting.json",
            version["full_recompute_accounting"],
        )
        write_json(
            version_dir / "checks.json",
            {
                "affected_partitions": version["affected_partitions"],
                "incremental_vs_full_checks": version["incremental_vs_full_checks"],
                "oracle_checks": version["oracle_checks"],
                "accounting_reduction": version["accounting_reduction"],
            },
        )

    latest_dir = output / "latest"
    write_json(latest_dir / "plan.json", report["latest_plan"])
    _write_query_results(
        latest_dir / "results",
        {
            query_id: execution.result
            for query_id, execution in latest_executions.items()
        },
    )
    _write_partials(latest_dir / "partials", latest_executions)
    write_json(output / "exchange_ledger.json", ledger.aggregate_entries())
    write_jsonl(output / "exchange_rows.jsonl", ledger.jsonl_rows())
    write_json(
        output / "accounting_summary.json",
        ledger.summary(
            versions[-1]["version"] if versions else None,
            query_ids=query_ids,
            node_count=node_count,
        ),
    )
    write_json(output / "report.json", report)


def run_demo(
    output_directory: str | Path = "out/demo",
    *,
    seed: int = 20261129,
    nodes: int = 8,
) -> dict[str, Any]:
    output = Path(output_directory)
    _reset_demo_directory(output)
    catalog_dir = output / "catalog"
    spec_path = output / "query_spec.json"
    manifest = generate_dataset(
        catalog_dir,
        seed=seed,
        nodes=nodes,
        spec_path=spec_path,
    )
    full_base = run_full_analysis(
        catalog_dir,
        spec_path,
        output / "full_base",
        version=0,
    )
    incremental = run_incremental_analysis(
        catalog_dir,
        spec_path,
        output / "incremental",
        baseline_version=0,
    )
    full_final = run_full_analysis(
        catalog_dir,
        spec_path,
        output / "full_final",
        version=None,
    )
    demo_report = {
        "format_version": 1,
        "mode": "demo",
        "verified": (
            full_base["verified"]
            and incremental["verified"]
            and full_final["verified"]
        ),
        "seed": seed,
        "nodes": nodes,
        "catalog_manifest": manifest,
        "full_base": {
            "report": "full_base/report.json",
            "verified": full_base["verified"],
            "accounting": full_base["accounting"],
        },
        "incremental": {
            "report": "incremental/report.json",
            "verified": incremental["verified"],
            "latest_accounting": incremental["latest_accounting"],
            "versions": [
                {
                    "version": version["version"],
                    "batch": version["batch"],
                    "affected_partitions": version["affected_partitions"],
                    "accounting_reduction": version["accounting_reduction"],
                }
                for version in incremental["versions"]
            ],
        },
        "full_final": {
            "report": "full_final/report.json",
            "verified": full_final["verified"],
            "accounting": full_final["accounting"],
        },
    }
    write_json(output / "demo_report.json", demo_report)
    return demo_report


def _reset_demo_directory(output: Path) -> None:
    resolved = output.resolve()
    if resolved == Path("/") or resolved == Path.cwd().resolve():
        raise KernelError(
            "E_OUTPUT_PATH",
            f"refusing to clear unsafe demo output path '{output}'",
            field="output",
        )
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
