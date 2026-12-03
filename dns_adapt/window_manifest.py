"""Persist per-experiment offset masks and valid target counts (requirement 2)."""

from __future__ import annotations

import json
import os

from .windowing import build_dataset, build_step_mask


def write_window_manifests(cfg: dict, prepared: dict) -> list[str]:
    out_paths = []
    metric_dir = cfg["paths"]["metric_dir"]
    os.makedirs(metric_dir, exist_ok=True)
    stoi = prepared["vocab"]["stoi"]
    for experiment in cfg["experiments"]:
        window = experiment["window"]
        k_list = list(experiment["k_list"])
        dataset = build_dataset(prepared["train"], stoi, window, k_list)
        step_info = {}
        for k in k_list:
            sample_mask = build_step_mask(window, window, k).astype(int).tolist()
            step_info[str(k)] = {
                "offset": k,
                "mask_template_full_window": sample_mask,
                "valid_target_positions": dataset["valid_counts"][k],
            }
        manifest = {
            "experiment": experiment["name"],
            "window": window,
            "k_list": k_list,
            "n_windows": int(dataset["x"].shape[0]),
            "steps": step_info,
            "example_window": {
                "tokens": dataset["x"][0].tolist(),
                "masks": {str(k): dataset["masks"][k][0].astype(int).tolist() for k in k_list},
                "targets": {str(k): dataset["targets"][k][0].tolist() for k in k_list},
            },
        }
        path = os.path.join(metric_dir, f"window_manifest_{experiment['name']}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, ensure_ascii=False)
        out_paths.append(path)
    return out_paths

