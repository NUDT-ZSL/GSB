"""Experiment orchestration and JSON/artifact reporting."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .attention import (
    Projections,
    apply_adjacency_attention_mask,
    block_sparse_attention_forward,
    project_sample,
)
from .config import Config, normalize_config
from .errors import ConfigError, E_BAD_CONFIG
from .generator import (
    KeyAtomPair,
    MolecularSample,
    generate_molecular_samples,
)
from .index import build_sparse_index, sparse_index_as_json
from .metrics import (
    build_compute_account,
    compare_attention_outputs,
    evaluate_key_atom_pairs,
)
from .reference import full_attention_reference


_RUN_CONTROL_KEYS = {
    "runs",
    "configs",
    "sparsity_configs",
    "comparison_sparsities",
}


@dataclass(frozen=True)
class PreparedRun:
    run_index: int
    config: Config
    sample: MolecularSample
    key_atom_pairs: tuple[KeyAtomPair, ...]
    top_k: int


def _merge(base: Mapping[str, Any], override: Any) -> dict[str, Any]:
    if isinstance(override, Mapping):
        merged = dict(base)
        merged.update(override)
        return merged
    if isinstance(override, (int, float)) and not isinstance(override, bool):
        merged = dict(base)
        merged["sparsity"] = override
        return merged
    raise ConfigError(
        "runs",
        "each run override must be a configuration object or a sparsity number",
    )


def split_run_configurations(document: Any) -> list[dict[str, Any]]:
    """Expand a config file into one or more run configurations."""

    if isinstance(document, list):
        if not document:
            raise ConfigError("runs", "config list must not be empty")
        runs: list[dict[str, Any]] = []
        for item in document:
            if not isinstance(item, Mapping):
                raise ConfigError("runs", "each run must be a JSON object")
            runs.append(dict(item))
        return runs
    if not isinstance(document, Mapping):
        raise ConfigError("config", "configuration must be a JSON object or list")

    base = {
        key: value for key, value in document.items() if key not in _RUN_CONTROL_KEYS
    }
    if "runs" in document or "configs" in document:
        values = document.get("runs", document.get("configs"))
        if not isinstance(values, list) or not values:
            raise ConfigError("runs", "runs/configs must be a non-empty list")
        return [_merge(base, value) for value in values]

    if "sparsity_configs" in document:
        values = document["sparsity_configs"]
        if not isinstance(values, list) or not values:
            raise ConfigError(
                "sparsity_configs", "sparsity_configs must be a non-empty list"
            )
        return [_merge(base, value) for value in values]

    if "comparison_sparsities" in document:
        values = document["comparison_sparsities"]
        if not isinstance(values, list) or not values:
            raise ConfigError(
                "comparison_sparsities",
                "comparison_sparsities must be a non-empty list",
            )
        runs = [dict(base)]
        for value in values:
            runs.append(_merge(base, value))
        return runs

    return [base]


def _generate_sample(config: Config) -> MolecularSample:
    return generate_molecular_samples(
        config.num_graphs,
        config.min_nodes,
        config.max_nodes,
        config.embedding_dim,
        config.block_size,
        config.sparsity,
        config.random_seed,
        edge_probability=config.edge_probability,
        block_signal=config.block_signal,
        noise_scale=config.noise_scale,
        key_pair_count=config.key_pair_count,
    )


def _resolve_key_atom_pairs(
    config: Config,
    sample: MolecularSample,
) -> tuple[KeyAtomPair, ...]:
    if config.key_atom_pairs is None:
        return sample.key_atom_pairs

    resolved: list[KeyAtomPair] = []
    for graph_index, query_local, key_local in config.key_atom_pairs:
        if graph_index >= config.num_graphs:
            raise ConfigError(
                "key_atom_pairs",
                "key atom pair graph index is outside the configured graph range",
                graph_index=graph_index,
            )
        node_count = int(sample.block_config.graph_node_counts[graph_index])
        if query_local >= node_count or key_local >= node_count:
            raise ConfigError(
                "key_atom_pairs",
                "key atom pair node index is outside the graph node range",
                graph_index=graph_index,
                query_local=query_local,
                key_local=key_local,
                node_count=node_count,
            )
        offset = int(sample.block_config.graph_node_offsets[graph_index])
        resolved.append(
            KeyAtomPair(
                graph_index=int(graph_index),
                query_local=int(query_local),
                key_local=int(key_local),
                query_node=offset + int(query_local),
                key_node=offset + int(key_local),
            )
        )
    return tuple(resolved)


def _preflight_runs(configurations: list[dict[str, Any]]) -> list[PreparedRun]:
    prepared: list[PreparedRun] = []

    for run_index, raw_config in enumerate(configurations):
        config = normalize_config(raw_config)
        sample = _generate_sample(config)

        for graph_index, block_count in enumerate(
            sample.block_config.graph_block_counts.tolist()
        ):
            for offset in config.global_block_offsets:
                if int(offset) >= int(block_count):
                    raise ConfigError(
                        "global_block_offsets",
                        "global block offset is outside a graph block range",
                        graph_index=graph_index,
                        offset=int(offset),
                        graph_block_count=int(block_count),
                    )

        num_key_blocks = sample.block_config.num_blocks
        if config.top_k is not None and config.top_k > num_key_blocks:
            raise ConfigError(
                "top_k",
                "top_k must not exceed the number of key blocks",
                top_k=config.top_k,
                num_key_blocks=num_key_blocks,
            )
        top_k = (
            int(config.top_k)
            if config.top_k is not None
            else max(
                1,
                min(
                    num_key_blocks,
                    int(
                        np.ceil(
                            (1.0 - config.sparsity) * float(num_key_blocks)
                        )
                    ),
                ),
            )
        )
        key_atom_pairs = _resolve_key_atom_pairs(config, sample)
        prepared.append(
            PreparedRun(
                run_index=run_index,
                config=config,
                sample=sample,
                key_atom_pairs=key_atom_pairs,
                top_k=top_k,
            )
        )
    return prepared


def _execute(
    config: Config,
    sample: MolecularSample,
    key_atom_pairs: tuple[KeyAtomPair, ...],
    top_k: int,
) -> dict[str, Any]:
    projections: Projections = project_sample(sample)
    attention_adjacency = (
        apply_adjacency_attention_mask(sample.adjacency)
        if config.use_adjacency_mask
        else None
    )
    sparse_index = build_sparse_index(
        sample.block_config,
        projections.query,
        projections.key,
        top_k=top_k,
        sparsity=config.sparsity,
        local_window_blocks=config.local_window_blocks,
        global_block_offsets=config.global_block_offsets,
        attention_score_scale=config.attention_score_scale,
    )
    sparse = block_sparse_attention_forward(
        projections.query,
        projections.key,
        projections.value,
        sparse_index,
        sample.block_config,
        attention_score_scale=config.attention_score_scale,
        attention_adjacency=attention_adjacency,
    )
    reference = full_attention_reference(
        projections.query,
        projections.key,
        projections.value,
        sample.block_config,
        attention_score_scale=config.attention_score_scale,
        attention_adjacency=attention_adjacency,
    )
    errors = compare_attention_outputs(
        sparse.output,
        reference.output,
        sample.node_valid_mask,
        tolerance=config.tolerance,
    )
    key_pair_metrics = evaluate_key_atom_pairs(
        key_atom_pairs,
        sparse.attention_weights,
        reference.attention_weights,
        sample.block_config,
        tolerance=config.tolerance,
    )
    compute_account = build_compute_account(
        sparse_index,
        sample.block_config,
        sparse,
        reference,
        layer_name=config.layer_name,
    )
    return {
        "projections": projections,
        "sparse_index": sparse_index,
        "sparse": sparse,
        "reference": reference,
        "errors": errors,
        "key_pair_metrics": key_pair_metrics,
        "compute_account": compute_account,
    }


def _array_sha256(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def _save_arrays(run_directory: Path, execution: dict[str, Any], sample: MolecularSample) -> dict[str, str]:
    run_directory.mkdir(parents=True, exist_ok=True)
    sparse_index = execution["sparse_index"]
    sparse = execution["sparse"]
    reference = execution["reference"]
    projections = execution["projections"]
    arrays: dict[str, np.ndarray] = {
        "node_embeddings.npy": sample.node_embeddings,
        "adjacency.npy": sample.adjacency,
        "node_valid_mask.npy": sample.node_valid_mask,
        "graph_ids.npy": sample.graph_ids,
        "block_start.npy": sample.block_config.block_start,
        "block_valid_length.npy": sample.block_config.block_valid_length,
        "block_graph_ids.npy": sample.block_config.block_graph_ids,
        "node_to_block.npy": sample.block_config.node_to_block,
        "sparse_index.npy": sparse_index.indices,
        "projected_query.npy": projections.query,
        "projected_key.npy": projections.key,
        "projected_value.npy": projections.value,
        "sparse_attention_output.npy": sparse.output,
        "sparse_attention_weights.npy": sparse.attention_weights,
        "reference_attention_output.npy": reference.output,
        "reference_attention_weights.npy": reference.attention_weights,
    }
    artifacts: dict[str, str] = {}
    for filename, array in arrays.items():
        path = run_directory / filename
        np.save(path, np.ascontiguousarray(array), allow_pickle=False)
        artifacts[filename] = _array_sha256(array)

    return artifacts


def _run_report(prepared: PreparedRun, output_directory: Path) -> dict[str, Any]:
    execution = _execute(
        prepared.config,
        prepared.sample,
        prepared.key_atom_pairs,
        prepared.top_k,
    )

    repeat_sample = _generate_sample(prepared.config)
    repeat_pairs = _resolve_key_atom_pairs(prepared.config, repeat_sample)
    repeat_execution = _execute(
        prepared.config,
        repeat_sample,
        repeat_pairs,
        prepared.top_k,
    )

    sample_hashes_match = prepared.sample.hashes() == repeat_sample.hashes()
    sparse_index_hash_match = (
        execution["sparse_index"].hash() == repeat_execution["sparse_index"].hash()
    )
    attention_output_hash_match = (
        execution["sparse"].output_hash()
        == repeat_execution["sparse"].output_hash()
    )
    attention_weights_hash_match = (
        execution["sparse"].weights_hash()
        == repeat_execution["sparse"].weights_hash()
    )
    compute_account_hash_match = (
        execution["compute_account"]["account_sha256"]
        == repeat_execution["compute_account"]["account_sha256"]
    )
    deterministic = bool(
        sample_hashes_match
        and sparse_index_hash_match
        and attention_output_hash_match
        and attention_weights_hash_match
        and compute_account_hash_match
    )

    run_artifact_directory = (
        output_directory / "artifacts" / f"run_{prepared.run_index:02d}"
    )
    artifacts = _save_arrays(
        run_artifact_directory,
        execution,
        prepared.sample,
    )
    relative_artifact_paths = {
        filename: str(
            Path("artifacts") / f"run_{prepared.run_index:02d}" / filename
        )
        for filename in artifacts
    }

    sparse_index_report = sparse_index_as_json(execution["sparse_index"])
    sparse_report = {
        **execution["sparse"].summary(),
        "output": execution["sparse"].output.tolist(),
        "attention_weights_sha256": execution["sparse"].weights_hash(),
        "attention_weights_artifact": "sparse_attention_weights.npy",
    }
    reference_report = {
        **execution["reference"].summary(),
        "output": execution["reference"].output.tolist(),
        "attention_weights_sha256": execution["reference"].weights_hash(),
        "attention_weights_artifact": "reference_attention_weights.npy",
    }

    return {
        "run_index": prepared.run_index,
        "config": prepared.config.summary(),
        "effective_config": {
            "top_k": prepared.top_k,
            "num_query_blocks": prepared.sample.block_config.num_blocks,
            "num_key_blocks": prepared.sample.block_config.num_blocks,
            "key_atom_pair_count": len(prepared.key_atom_pairs),
            "layer_name": prepared.config.layer_name,
        },
        "sample": prepared.sample.summary(),
        "sparse_index": sparse_index_report,
        "attention": sparse_report,
        "reference_attention": reference_report,
        "errors": execution["errors"],
        "key_atom_pairs": execution["key_pair_metrics"],
        "compute": execution["compute_account"],
        "reproducibility": {
            "deterministic": deterministic,
            "sample_hashes_match": sample_hashes_match,
            "sparse_index_hash_match": sparse_index_hash_match,
            "attention_output_hash_match": attention_output_hash_match,
            "attention_weights_hash_match": attention_weights_hash_match,
            "compute_account_hash_match": compute_account_hash_match,
        },
        "artifacts": relative_artifact_paths,
        "artifact_sha256": artifacts,
    }


def run_experiment(
    document: Any,
    output_directory: str | Path,
) -> dict[str, Any]:
    """Validate, execute, and report one or more sparsity configurations."""

    output_path = Path(output_directory)
    output_path.mkdir(parents=True, exist_ok=True)
    configurations = split_run_configurations(document)
    prepared_runs = _preflight_runs(configurations)
    run_reports = [
        _run_report(prepared, output_path) for prepared in prepared_runs
    ]

    sample_hash_keys = sorted(run_reports[0]["sample"]["hashes"].keys())
    first_hashes = run_reports[0]["sample"]["hashes"]
    same_sample_across_runs = all(
        report["sample"]["hashes"].get(key) == first_hashes.get(key)
        for report in run_reports
        for key in sample_hash_keys
    )
    all_runs_deterministic = all(
        report["reproducibility"]["deterministic"] for report in run_reports
    )

    comparison_runs = [
        {
            "run_index": report["run_index"],
            "sparsity": report["config"]["sparsity"],
            "top_k": report["effective_config"]["top_k"],
            "skipped_key_block_ratio": report["compute"]["skipped_key_block_ratio"],
            "score_computation_savings": report["compute"][
                "score_computation_savings"
            ],
            "max_abs_error": report["errors"]["max_abs_error"],
            "mean_abs_error": report["errors"]["mean_abs_error"],
            "within_reference_tolerance": report["errors"]["within_tolerance"],
            "all_pair_weights_within_tolerance": report["key_atom_pairs"][
                "all_pair_weights_within_tolerance"
            ],
            "all_pair_rows_within_tolerance": report["key_atom_pairs"][
                "all_pair_rows_within_tolerance"
            ],
            "deterministic": report["reproducibility"]["deterministic"],
        }
        for report in run_reports
    ]
    ordered_comparison = sorted(
        comparison_runs,
        key=lambda item: (float(item["sparsity"]), int(item["run_index"])),
    )

    result: dict[str, Any] = {
        "ok": True,
        "schema_version": "1.0",
        "output_directory": str(output_path.resolve()),
        "run_count": len(run_reports),
        "runs": run_reports,
        "comparison": {
            "same_sample_across_runs": bool(same_sample_across_runs),
            "all_runs_deterministic": bool(all_runs_deterministic),
            "runs": comparison_runs,
            "ordered_by_sparsity": ordered_comparison,
        },
    }
    if len(run_reports) == 1:
        primary = run_reports[0]
        result.update(
            {
                "config": primary["config"],
                "sparse_index": primary["sparse_index"],
                "attention_output": primary["attention"]["output"],
                "attention_tensor": primary["attention"]["output"],
                "reference_attention_output": primary["reference_attention"]["output"],
                "errors": primary["errors"],
                "max_abs_error": primary["errors"]["max_abs_error"],
                "mean_abs_error": primary["errors"]["mean_abs_error"],
                "key_atom_pairs": primary["key_atom_pairs"],
                "compute": primary["compute"],
                "skipped_key_block_ratio": primary["compute"][
                    "skipped_key_block_ratio"
                ],
                "score_computation_savings": primary["compute"][
                    "score_computation_savings"
                ],
                "compute_savings": primary["compute"]["compute_savings"],
                "reproducibility": primary["reproducibility"],
            }
        )
    return result


def write_result_json(result: Mapping[str, Any], output_directory: str | Path) -> Path:
    output_path = Path(output_directory)
    output_path.mkdir(parents=True, exist_ok=True)
    result_path = output_path / "result.json"
    encoded = json.dumps(
        result,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )
    result_path.write_text(encoded + "\n", encoding="utf-8")
    # A second conventional name makes the report easy to discover without
    # making either file an alternative interpretation of the results.
    (output_path / "report.json").write_text(encoded + "\n", encoding="utf-8")
    return result_path


def invalid_result(error: ConfigError, config_path: str | Path | None = None) -> dict[str, Any]:
    error_payload = error.as_dict()
    payload: dict[str, Any] = {
        "ok": False,
        "schema_version": "1.0",
        "code": E_BAD_CONFIG,
        "error_code": E_BAD_CONFIG,
        "business_error_code": E_BAD_CONFIG,
        "numeric_error_code": 1001,
        "exit_code": 2,
        "stage": "configuration_validation",
        "rejected_before_attention": True,
        "error": error_payload,
        "field": error.field,
    }
    if config_path is not None:
        payload["config_path"] = str(config_path)
    return payload
