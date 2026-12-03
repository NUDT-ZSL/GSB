"""Entry point: numerical stability checks on hand-built edge-case inputs."""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.composite import CompositeActivation
from src.utils import (
    ARTIFACT_DIR,
    check_finite,
    ensure_dir,
    load_config,
    write_json,
)


def build_scenarios(dim):
    rng = np.random.default_rng(42)
    base = rng.normal(0.0, 1.0, size=(2, dim))
    scenarios = {
        "normal_baseline": base,
        "saturation_region": np.concatenate([
            rng.uniform(15.0, 40.0, size=(2, dim)),
            rng.uniform(-40.0, -15.0, size=(2, dim)),
        ], axis=0),
        "tiny_variance": np.concatenate([
            np.full((2, dim), 3.0) + rng.normal(0.0, 1e-8, size=(2, dim)),
            np.full((2, dim), -2.0) + rng.normal(0.0, 1e-9, size=(2, dim)),
        ], axis=0),
        "extreme_values": np.concatenate([
            rng.uniform(1e5, 1e7, size=(2, dim)),
            rng.uniform(-1e7, -1e5, size=(2, dim)),
        ], axis=0),
        "mixed_extreme": np.where(
            rng.uniform(size=(4, dim)) > 0.5,
            rng.uniform(1e4, 1e6, size=(4, dim)),
            rng.uniform(-1e6, -1e4, size=(4, dim)),
        ),
        "astronomic_values": np.concatenate([
            rng.uniform(1e12, 1e15, size=(2, dim)),
            rng.uniform(-1e15, -1e12, size=(2, dim)),
        ], axis=0),
    }
    return scenarios


def run(cfg):
    dim = cfg["n_features"]
    layer = CompositeActivation(dim, cfg, name="stability_layer")
    scenarios = build_scenarios(dim)
    # Inflate the affine scale so the normalized pre-activation is pushed into
    # the activation saturation region even though normalization bounds x_hat.
    layer.gamma = np.full((dim,), 60.0, dtype=np.float64)
    if layer.beta is not None:
        layer.beta = np.linspace(-40.0, 40.0, dim)
    report = {
        "config": {"normalization": cfg["normalization"],
                   "activation": cfg["activation"],
                   "epsilon": cfg["epsilon"],
                   "variance_floor": cfg["variance_floor"]},
        "scenarios": {},
    }

    for scenario_name, x in scenarios.items():
        out = layer.forward(x)
        grad_out = np.ones_like(out)
        grads = layer.backward(grad_out)["stability_layer"]
        stability = layer.last_stability

        elementwise = stability["elementwise"]
        per_element = []
        for idx in np.ndindex(x.shape):
            per_element.append({
                "position": list(idx),
                "input": float(x[idx]),
                "overflow_guard": bool(elementwise["overflow_guard_mask"][idx]),
                "tiny_variance_guard": bool(elementwise["tiny_variance_mask"][idx]),
                "saturation_guard": bool(elementwise["saturation_mask"][idx]),
                "underflow_guard": bool(elementwise["underflow_mask"][idx]),
                "raw_minus_protected": float(elementwise["raw_minus_protected"][idx]),
                "protected_output": float(out[idx]),
            })

        report["scenarios"][scenario_name] = {
            "input_finite": check_finite("input", x),
            "output_finite": check_finite("output", out),
            "grad_input_finite": check_finite("grad_input", grads["grad_input"]),
            "guard_counts": {
                "overflow": int(elementwise["overflow_guard_mask"].sum()),
                "tiny_variance": int(elementwise["tiny_variance_mask"].sum()),
                "saturation": int(elementwise["saturation_mask"].sum()),
                "underflow": int(elementwise["underflow_mask"].sum()),
            },
            "max_raw_minus_protected": float(
                np.max(np.abs(elementwise["raw_minus_protected"]))),
            "per_element": per_element,
            "layer_statistics": layer.statistics(),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description="Numerical stability checks")
    parser.add_argument("--config", default="default")
    args = parser.parse_args()

    cfg = load_config(args.config)
    report = run(cfg)
    out_dir = ensure_dir(os.path.join(ARTIFACT_DIR, "stability"))
    tag = "%s_%s" % (cfg["normalization"].lower(), cfg["activation"].lower())
    path = os.path.join(out_dir, "stability_%s.json" % tag)
    write_json(path, report)

    print("[stability_check] %s + %s" % (cfg["normalization"], cfg["activation"]))
    for name, scenario in report["scenarios"].items():
        counts = scenario["guard_counts"]
        finite = scenario["output_finite"]["all_finite"] and \
            scenario["grad_input_finite"]["all_finite"]
        print("  %-18s guards overflow=%d tinyvar=%d sat=%d underflow=%d | "
              "finite=%s | max raw-protected diff=%.3e"
              % (name, counts["overflow"], counts["tiny_variance"],
                 counts["saturation"], counts["underflow"], finite,
                 scenario["max_raw_minus_protected"]))
    print("[stability_check] wrote %s" % path)


if __name__ == "__main__":
    main()
