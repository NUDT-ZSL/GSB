"""End-to-end pipeline, shard merge, artifact writing and result comparison."""

from __future__ import annotations

import csv
import json
import os
from typing import Any

from . import RESULT_FORMAT, __version__
from .aggregate import aggregate_preference
from .contributions import build_contributions
from .coverage import build_coverage, render_coverage_markdown
from .errors import ConfigError, GraphValidationError
from .graph_io import dump_json, load_bundle
from .rank import rank_candidates
from .report import render_recommendations_markdown
from .sampling import sample_for_target
from .schema import normalize_config
from .validate import validate_graph


def _marker(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **details}


def resolve_targets_candidates(
    graph: dict[str, Any],
    target_ids: list[str] | None,
    candidate_ids: list[str] | None,
) -> tuple[list[str], list[str]]:
    node_by_id = {node["id"]: node for node in graph["nodes"] if isinstance(node, dict) and "id" in node}
    job_ids = sorted(node_id for node_id, node in node_by_id.items() if node.get("type") == "job")
    targets = list(target_ids) if target_ids is not None else job_ids
    candidates = list(candidate_ids) if candidate_ids is not None else job_ids
    for target_id in targets:
        node = node_by_id.get(target_id)
        if node is None:
            raise ConfigError(f"target job '{target_id}' does not exist in graph")
        if node.get("type") != "job":
            raise ConfigError(f"target '{target_id}' must be a job node, got type {node.get('type')!r}")
    for candidate_id in candidates:
        if candidate_id not in node_by_id:
            raise ConfigError(f"candidate job '{candidate_id}' does not exist in graph")
    return targets, candidates


def run_pipeline(
    graph: dict[str, Any],
    config: dict[str, Any] | str | None = None,
    target_ids: list[str] | None = None,
    candidate_ids: list[str] | None = None,
    shard: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Validate the graph and run the full recommendation pipeline.

    When ``shard=(index, count)`` is given, the ordered target list is sliced
    with strided partitioning ``targets[index::count]``; shard bundles can be
    recombined with :func:`merge_bundles` to reproduce the whole-run bundle.
    """
    cfg = normalize_config(config)
    report = validate_graph(graph)
    if not report.ok:
        raise GraphValidationError(report.errors, report.to_dict())

    targets, candidates = resolve_targets_candidates(graph, target_ids, candidate_ids)
    shard_info = None
    if shard is not None:
        shard_index, shard_count = shard
        if shard_count < 1 or shard_index < 0 or shard_index >= shard_count:
            raise ConfigError(f"invalid shard specification: {shard}")
        targets = targets[shard_index::shard_count]
        shard_info = {"index": shard_index, "count": shard_count}

    results: dict[str, dict[str, Any]] = {}
    total_contribution_records = 0
    for target_id in targets:
        sampling = sample_for_target(graph, target_id, cfg)
        preference = aggregate_preference(graph, sampling, cfg)
        ranking, rank_context = rank_candidates(graph, preference, candidates, cfg)
        contributions = build_contributions(graph, sampling, preference, ranking, rank_context, cfg)

        markers = list(sampling["markers"])
        if preference["degraded"]:
            markers.append(
                _marker(
                    "PREFERENCE_DEGRADED",
                    f"target '{target_id}' preference norm {preference['norm']:.3e} "
                    f"< eps {preference['norm_eps']:.0e}; zero preference vector and 0 scores propagated",
                    target_id=target_id,
                    norm=preference["norm"],
                    norm_eps=preference["norm_eps"],
                )
            )
        for entry in ranking:
            if entry["candidate_degenerate"]:
                markers.append(
                    _marker(
                        "CANDIDATE_DEGENERATE",
                        f"candidate '{entry['candidate_id']}' feature norm {entry['candidate_norm']:.3e} "
                        f"< eps; cosine score defined as 0",
                        target_id=target_id,
                        candidate_id=entry["candidate_id"],
                        norm=entry["candidate_norm"],
                    )
                )
        for candidate_block in contributions["candidates"]:
            total_contribution_records += len(candidate_block["neighbor_contributions"])
            if not candidate_block["explainable"]:
                markers.append(
                    _marker(
                        "CONTRIBUTION_UNEXPLAINABLE",
                        f"target '{target_id}' candidate '{candidate_block['candidate_id']}' contribution sum "
                        f"{candidate_block['contribution_sum']!r} != score {candidate_block['score']!r} "
                        f"(abs error {candidate_block['contribution_abs_error']:.3e})",
                        target_id=target_id,
                        candidate_id=candidate_block["candidate_id"],
                        contribution_sum=candidate_block["contribution_sum"],
                        score=candidate_block["score"],
                        abs_error=candidate_block["contribution_abs_error"],
                    )
                )

        results[target_id] = {
            "sampling": sampling,
            "preference": preference,
            "ranking": ranking,
            "contributions": contributions,
            "markers": markers,
        }

    coverage = build_coverage(results, cfg)
    bundle = {
        "format": RESULT_FORMAT,
        "version": __version__,
        "config": cfg,
        "graph_meta": graph.get("meta", {}),
        "shard": shard_info,
        "target_ids": list(targets),
        "candidate_ids": list(candidates),
        "results": results,
        "coverage": coverage,
        "manifest": {
            "targets": len(targets),
            "candidates": len(candidates),
            "contribution_records": total_contribution_records,
            "marker_total": sum(len(result["markers"]) for result in results.values()),
        },
    }
    return bundle


def merge_bundles(bundles: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge strided shard bundles back into one whole-run bundle.

    Shard ``i`` owns global target positions ``i, i+n, i+2, ...``; the merged
    target order is reconstructed by interleaving the shard target lists.
    """
    if not bundles:
        raise ConfigError("no shard bundles to merge")
    shards = sorted(bundles, key=lambda bundle: (bundle.get("shard") or {}).get("index", 0))
    shard_count = (shards[0].get("shard") or {}).get("count")
    if shard_count is None or any((bundle.get("shard") or {}).get("count") != shard_count for bundle in shards):
        raise ConfigError("all bundles must be shard bundles with the same shard count")
    config_signatures = {json.dumps(bundle["config"], sort_keys=True) for bundle in shards}
    if len(config_signatures) != 1:
        raise ConfigError("shard bundles were produced with different configs")
    if [bundle["candidate_ids"] for bundle in shards] and len({json.dumps(bundle["candidate_ids"]) for bundle in shards}) != 1:
        raise ConfigError("shard bundles have different candidate lists")

    merged_results: dict[str, dict[str, Any]] = {}
    ordered_targets: list[str] = []
    total_targets = sum(len(bundle["target_ids"]) for bundle in shards)
    for global_index in range(total_targets):
        owner = global_index % shard_count
        local_index = global_index // shard_count
        shard_bundle = shards[owner]
        target_id = shard_bundle["target_ids"][local_index]
        if target_id in merged_results:
            raise ConfigError(f"duplicate target '{target_id}' across shards")
        merged_results[target_id] = shard_bundle["results"][target_id]
        ordered_targets.append(target_id)

    config = shards[0]["config"]
    coverage = build_coverage(merged_results, config)
    total_records = sum(
        len(candidate["neighbor_contributions"])
        for result in merged_results.values()
        for candidate in result["contributions"]["candidates"]
    )
    return {
        "format": RESULT_FORMAT,
        "version": __version__,
        "config": config,
        "graph_meta": shards[0].get("graph_meta", {}),
        "shard": None,
        "target_ids": ordered_targets,
        "candidate_ids": list(shards[0]["candidate_ids"]),
        "results": merged_results,
        "coverage": coverage,
        "manifest": {
            "targets": len(ordered_targets),
            "candidates": len(shards[0]["candidate_ids"]),
            "contribution_records": total_records,
            "marker_total": sum(len(result["markers"]) for result in merged_results.values()),
            "merged_from_shards": [bundle.get("shard") for bundle in shards],
        },
    }


def _write_neighbor_csv(path: str, bundle: dict[str, Any]) -> None:
    columns = [
        "target_id", "item_order", "item_id", "edge_id", "edge_type", "channel",
        "neighbor_id", "neighbor_type", "degree", "bucket", "bucket_range_label",
        "edge_weight", "bucket_discount", "sample_weight", "selected",
        "selection_mode", "within_bucket_rank",
    ]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for target_id in bundle["target_ids"]:
            sampling = bundle["results"][target_id]["sampling"]
            for order, item in enumerate(sampling["neighbors"], start=1):
                row = dict(item)
                row["target_id"] = target_id
                row["item_order"] = order
                row["bucket_range_label"] = item.get("bucket_range_label")
                writer.writerow(row)


def write_bundle(out_dir: str, bundle: dict[str, Any], validation_report: dict[str, Any] | None = None) -> None:
    os.makedirs(out_dir, exist_ok=True)
    dump_json(os.path.join(out_dir, "result_bundle.json"), bundle)
    dump_json(
        os.path.join(out_dir, "neighbor_samples.json"),
        {tid: bundle["results"][tid]["sampling"] for tid in bundle["target_ids"]},
    )
    dump_json(
        os.path.join(out_dir, "preferences.json"),
        {tid: bundle["results"][tid]["preference"] for tid in bundle["target_ids"]},
    )
    dump_json(
        os.path.join(out_dir, "rankings.json"),
        {tid: bundle["results"][tid]["ranking"] for tid in bundle["target_ids"]},
    )
    dump_json(
        os.path.join(out_dir, "contributions.json"),
        {tid: bundle["results"][tid]["contributions"] for tid in bundle["target_ids"]},
    )
    dump_json(os.path.join(out_dir, "coverage_report.json"), bundle["coverage"])
    with open(os.path.join(out_dir, "coverage_report.md"), "w", encoding="utf-8") as handle:
        handle.write(render_coverage_markdown(bundle["coverage"]))
    with open(os.path.join(out_dir, "recommendations.md"), "w", encoding="utf-8") as handle:
        handle.write(render_recommendations_markdown(bundle))
    _write_neighbor_csv(os.path.join(out_dir, "neighbor_list.csv"), bundle)
    if validation_report is not None:
        dump_json(os.path.join(out_dir, "validation_report.json"), validation_report)


def compare_bundles(path_a: str, path_b: str) -> list[str]:
    """Deep-compare the semantic result payloads of two bundle paths/dirs."""
    bundle_a = load_bundle(path_a)
    bundle_b = load_bundle(path_b)
    diffs: list[str] = []

    def walk(a: Any, b: Any, path: str) -> None:
        if len(diffs) > 20:
            return
        if isinstance(a, dict) and isinstance(b, dict):
            if set(a.keys()) != set(b.keys()):
                diffs.append(f"{path}: keys differ ({sorted(a.keys())} vs {sorted(b.keys())})")
                return
            for key in sorted(a):
                walk(a[key], b[key], f"{path}.{key}")
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                diffs.append(f"{path}: list length {len(a)} != {len(b)}")
                return
            for index, (value_a, value_b) in enumerate(zip(a, b)):
                walk(value_a, value_b, f"{path}[{index}]")
        elif isinstance(a, float) or isinstance(b, float):
            if abs(float(a) - float(b)) > 1e-12 * max(1.0, abs(float(a)), abs(float(b))):
                diffs.append(f"{path}: float {a!r} != {b!r}")
        elif a != b:
            diffs.append(f"{path}: {a!r} != {b!r}")

    walk(bundle_a.get("results"), bundle_b.get("results"), "results")
    walk(bundle_a.get("coverage"), bundle_b.get("coverage"), "coverage")
    walk(bundle_a.get("target_ids"), bundle_b.get("target_ids"), "target_ids")
    walk(bundle_a.get("candidate_ids"), bundle_b.get("candidate_ids"), "candidate_ids")
    return diffs
