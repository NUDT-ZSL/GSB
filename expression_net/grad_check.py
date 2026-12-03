"""Entry point: elementwise gradient/forward verification.

Three independent checks are emitted:
  1. manual composite layer vs self-written reverse-mode AD;
  2. reverse-mode AD vs central finite differences (second opinion);
  3. full network manual gradients vs the reference AD network.
"""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.composite import CompositeActivation
from src.network import ExpressionNet
from src.reference_autodiff import (
    numerical_composite_grads,
    reference_composite_grads,
)
from src.reference_network import reference_network_grads
from src.synthetic import SyntheticExpressionDataset
from src.utils import (
    ARTIFACT_DIR,
    elementwise_error,
    ensure_dir,
    format_error_block,
    load_config,
    write_json,
    write_text,
)


def check_composite_layer(cfg):
    rng = np.random.default_rng(cfg["seed"] + 11)
    batch, dim = 6, cfg["n_features"]
    # Mix normal and extreme rows to exercise protection branches.
    x = rng.normal(0.0, 1.0, size=(batch, dim))
    x[0] = rng.uniform(40.0, 70.0, size=dim)
    x[1] = rng.uniform(-70.0, -40.0, size=dim)
    x[2] = 5.0 + rng.normal(0.0, 1e-7, size=dim)
    grad_out = rng.normal(0.0, 1.0, size=(batch, dim))

    layer = CompositeActivation(dim, cfg, name="check_layer")
    forward = layer.forward(x)
    manual = layer.backward(grad_out)["check_layer"]

    ad = reference_composite_grads(x, grad_out, layer.gamma, layer.beta, cfg)
    numeric = numerical_composite_grads(x, layer.gamma, layer.beta, cfg)

    results = {
        "config": {"normalization": cfg["normalization"],
                   "activation": cfg["activation"]},
        "manual_vs_autodiff": {
            "forward": elementwise_error(ad["forward"], forward),
            "grad_input": elementwise_error(ad["grad_input"],
                                            manual["grad_input"]),
            "grad_gamma": elementwise_error(ad["grad_gamma"],
                                            manual["grad_gamma"]),
        },
        "autodiff_vs_numerical": {
            "grad_input": elementwise_error(
                numeric["numerical"]["grad_input"],
                numeric["autodiff"]["grad_input"]),
            "grad_gamma": elementwise_error(
                numeric["numerical"]["grad_gamma"],
                numeric["autodiff"]["grad_gamma"]),
        },
    }
    if layer.beta is not None:
        results["manual_vs_autodiff"]["grad_beta"] = elementwise_error(
            ad["grad_beta"], manual["grad_beta"])
        results["autodiff_vs_numerical"]["grad_beta"] = elementwise_error(
            numeric["numerical"]["grad_beta"],
            numeric["autodiff"]["grad_beta"])
    return results


def check_full_network(cfg, dataset):
    net = ExpressionNet(cfg["n_features"], cfg["hidden_dims"],
                        cfg["n_expr"], cfg)
    x = dataset["train"]["features"][:24]
    target = dataset["train"]["targets"][:24]
    pred = net.forward(x, record_stability=False)
    manual = net.backward(pred, target)
    reference = reference_network_grads(net, x, target)

    report = {"forward": elementwise_error(reference["pred"], pred)}
    for layer_name, layer_grads in manual.items():
        if not isinstance(layer_grads, dict):
            continue
        for key, value in layer_grads.items():
            if not key.startswith("grad_") or value is None:
                continue
            ref_key = layer_name + "." + key.replace("grad_", "")
            if ref_key in reference["grads"]:
                report[ref_key] = elementwise_error(
                    reference["grads"][ref_key], value)
    return report


def render_text(composite_results, network_results):
    lines = ["# Gradient verification report", ""]
    for result in composite_results:
        tag = "%s + %s" % (result["config"]["normalization"],
                           result["config"]["activation"])
        lines.append("### Composite layer: %s" % tag)
        for group, tensors in result["manual_vs_autodiff"].items():
            lines.append(format_error_block("manual vs AD: " + group, tensors))
        for group, tensors in result["autodiff_vs_numerical"].items():
            lines.append(format_error_block("AD vs numerical: " + group, tensors))
        lines.append("")
    lines.append("### Full network manual vs AD")
    for name, stats in network_results.items():
        lines.append(format_error_block(name, stats))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Gradient correctness checks")
    parser.add_argument("--config", default="default")
    parser.add_argument("--all-combos", action="store_true",
                        help="check all four normalization/activation combos")
    args = parser.parse_args()

    if args.all_combos:
        config_names = ["layernorm_gelu", "layernorm_sigmoid",
                        "rmsnorm_gelu", "rmsnorm_sigmoid"]
    else:
        config_names = [args.config]

    composite_results = []
    network_results = None
    for name in config_names:
        cfg = load_config(name)
        composite_results.append(check_composite_layer(cfg))
        if network_results is None:
            dataset = SyntheticExpressionDataset(cfg).build()
            network_results = check_full_network(cfg, dataset)

    out_dir = ensure_dir(os.path.join(ARTIFACT_DIR, "gradcheck"))
    write_json(os.path.join(out_dir, "gradient_check.json"), {
        "composite_layers": composite_results,
        "full_network": network_results,
    })
    text = render_text(composite_results, network_results)
    write_text(os.path.join(out_dir, "gradient_check.txt"), text)
    print(text)
    print("\n[grad_check] artifacts written to %s" % out_dir)


if __name__ == "__main__":
    main()
