"""Sanity check: how well the adjudicated clustering recovers known groups.

Uses Adjusted Rand Index against the generator's latent labels. This is an
auxiliary diagnostic only; model selection never uses the latent labels.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from soil_ncv.config import load_config  # noqa: E402
from soil_ncv.generator import generate_dataset  # noqa: E402
from soil_ncv.loader import load_dataset  # noqa: E402
from soil_ncv.transform import fit_fold_transform  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    args = parser.parse_args()

    config = load_config(args.config)
    dataset = generate_dataset(
        seed=config["seed"],
        n_points=config["n_points"],
        n_groups=config["n_groups"],
        n_horizons=config["n_horizons"],
    )
    data_path = PROJECT_ROOT / "outputs" / "sanity_records.json"
    from soil_ncv.generator import write_dataset

    write_dataset(dataset, data_path, config["data_scale"])
    loaded = load_dataset(data_path)

    results_path = (
        PROJECT_ROOT / config["output_dir"] / "results.json"
    )
    results = json.loads(results_path.read_text("utf-8"))
    decision = results["final_adjudication"]
    feature_set = decision["selected_feature_set"]
    k = decision["selected_k"]

    name_to_col = {
        name: index for index, name in enumerate(loaded["feature_names"])
    }
    columns = [name_to_col[name] for name in feature_set]
    X = loaded["X"][:, columns]
    transform = fit_fold_transform(
        X, feature_set, int(config["max_selected_features"])
    )
    X_scaled = transform.transform_train(X)
    model = KMeans(
        n_clusters=k,
        n_init=10,
        random_state=12345 & 0xFFFFFFFF,
        init="k-means++",
        algorithm="lloyd",
    )
    labels = model.fit_predict(X_scaled)
    ari = float(
        adjusted_rand_score(loaded["latent_groups"], labels)
    )
    payload = {
        "selected_combo": decision["selected_combo_key"],
        "known_n_groups": int(config["n_groups"]),
        "adjusted_rand_index_vs_latent_groups": round(ari, 10),
        "note": "Auxiliary diagnostic only; latent labels never drive selection.",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
