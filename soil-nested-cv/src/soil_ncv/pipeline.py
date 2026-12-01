"""End-to-end orchestration: generate, load, validate nested and direct runs."""

from __future__ import annotations

from pathlib import Path

from .adjudicate import adjudicate
from .bias import compare_workflows
from .config import CANONICAL_FEATURES
from .direct import run_direct_selection
from .generator import generate_dataset, write_dataset
from .loader import load_dataset
from .nested import run_nested_validation
from .reports import write_results


def run_pipeline(config: dict, project_dir: str | Path) -> dict:
    project_path = Path(project_dir)
    output_dir = project_path / config["output_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)

    dataset = generate_dataset(
        seed=config["seed"],
        n_points=config["n_points"],
        n_groups=config["n_groups"],
        n_horizons=config["n_horizons"],
    )
    data_path = output_dir / f"soil_records_{config['data_scale']}.json"
    write_dataset(dataset, data_path, config["data_scale"])

    loaded = load_dataset(data_path)
    X = loaded["X"]
    feature_names = loaded["feature_names"]
    if feature_names != list(CANONICAL_FEATURES):
        raise RuntimeError("loader returned an unexpected feature order")

    nested_result = run_nested_validation(X, feature_names, config)
    direct_result = run_direct_selection(X, feature_names, config)
    adjudicated = adjudicate(nested_result, config)
    bias = compare_workflows(nested_result, direct_result, adjudicated)

    data_info = {
        "data_file": str(data_path),
        "scale": loaded["scale"],
        "n_points": int(X.shape[0]),
        "feature_names": feature_names,
        "latent_groups": [int(value) for value in loaded["latent_groups"].tolist()],
        "point_ids": loaded["point_ids"],
        "X_rounded": [
            [round(float(value), 10) for value in row] for row in X.tolist()
        ],
        "known_group_centroids": dataset["metadata"]["group_centroids"],
    }

    paths = write_results(
        output_dir=output_dir,
        config=config,
        data_info=data_info,
        nested_result=nested_result,
        direct_result=direct_result,
        adjudicated=adjudicated,
        bias=bias,
    )
    return {
        "output_dir": str(output_dir),
        "paths": paths,
        "data_info": data_info,
        "nested_result": nested_result,
        "direct_result": direct_result,
        "adjudicated": adjudicated,
        "bias": bias,
        "loaded": loaded,
        "dataset": dataset,
    }
