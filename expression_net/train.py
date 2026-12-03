"""Entry point: end-to-end training, diagnostics and correlation report."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.synthetic import SyntheticExpressionDataset
from src.trainer import train
from src.utils import (
    ARTIFACT_DIR,
    check_finite,
    ensure_dir,
    load_config,
    write_json,
    write_text,
)


def save_loss_curve(history, path):
    lines = ["epoch,learning_rate,train_loss,val_loss,train_rmse,"
             "extreme_rmse,grad_max_abs_error,forward_max_abs_error"]
    for record in history:
        lines.append("%d,%.6g,%.10f,%.10f,%.10f,%.10f,%.6e,%.6e" % (
            record["epoch"], record["learning_rate"], record["train_loss"],
            record["val_loss"], record["train_rmse"], record["extreme_rmse"],
            record["grad_max_abs_error"], record["forward_max_abs_error"],
        ))
    write_text(path, "\n".join(lines))


def save_trajectory(trajectories, path):
    keys = [key for key in trajectories[0] if key != "epoch"]
    header = "epoch," + ",".join(keys)
    lines = [header]
    for record in trajectories:
        lines.append(",".join(
            ["%d" % record["epoch"]] + ["%.6e" % record[key] for key in keys]
        ))
    write_text(path, "\n".join(lines))


def build_report(result):
    history = result["history"]
    first, last = history[0], history[-1]
    lines = [
        "# Training / gradient-error correlation report",
        "",
        "loss: %.6f -> %.6f (first -> last epoch)"
        % (first["train_loss"], last["train_loss"]),
        "val loss: %.6f -> %.6f" % (first["val_loss"], last["val_loss"]),
        "train RMSE: %.6f -> %.6f" % (first["train_rmse"], last["train_rmse"]),
        "extreme-split RMSE: %.6f -> %.6f"
        % (first["extreme_rmse"], last["extreme_rmse"]),
        "gradient max abs error (manual vs AD): %.3e -> %.3e"
        % (first["grad_max_abs_error"], last["grad_max_abs_error"]),
        "forward max abs error (manual vs AD), final: %.3e"
        % last["forward_max_abs_error"],
        ("Pearson corr(injected grad error, induced RMSE gap): %.4f"
         if result["gradient_noise_injected"]
         else "Pearson corr(log1p(grad error), train RMSE): %.4f")
        % result["correlation_log_grad_error_vs_rmse"],
        "loss monotonic non-increasing: %s"
        % result["loss_monotonic_non_increasing"],
        "gradient noise injection: %s" % result["gradient_noise_injected"],
        "NaN/Inf violations: %d" % len(result["finite_violations"]),
        "dominant gradient-error layer: %s"
        % result["layer_error_aggregate"]["dominant_layer"],
        "",
        "## Epoch-wise worst gradient-error layer counts",
    ]
    for layer, count in sorted(
        result["layer_error_aggregate"]["worst_layer_epoch_counts"].items(),
        key=lambda kv: -kv[1],
    ):
        lines.append("  %-28s %d epochs" % (layer, count))
    lines.append("")
    lines.append("## Layer gradient-error vs expression-RMSE correlation")
    for layer, corr in sorted(
        result["layer_grad_error_rmse_correlation"].items(),
        key=lambda kv: -abs(kv[1]),
    ):
        lines.append("  %-28s Pearson=%.4f" % (layer, corr))
    lines.append("")
    lines.append("## Final composite-layer saturation health")
    final_health = result["layer_health_series"][-1]
    for layer, metrics in sorted(final_health.items()):
        if "mean_activation_deriv" in metrics:
            lines.append(
                "  %-28s mean deriv=%.3e min deriv=%.3e vanish frac=%.3f"
                % (layer, metrics["mean_activation_deriv"],
                   metrics["min_activation_deriv"], metrics["vanish_fraction"])
            )
    lines.append("")
    lines.append("## Per-layer final gradient error (max abs / max rel)")
    for name, stats in sorted(result["final_gradient_report"]["per_layer"].items()):
        lines.append("  %-28s abs=%.3e rel=%.3e"
                     % (name, stats["max_abs_error"], stats["max_rel_error"]))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Train expression network")
    parser.add_argument("--config", default="default")
    parser.add_argument("--inject-gradient-noise", action="store_true",
                        help="diagnostic: perturb first-layer grads to expose "
                             "the gradient-error/matching-error coupling")
    args = parser.parse_args()

    cfg = load_config(args.config)
    dataset = SyntheticExpressionDataset(cfg).build()
    result = train(cfg, dataset,
                   inject_gradient_noise=args.inject_gradient_noise)
    net = result["net"]

    out_dir = ensure_dir(os.path.join(ARTIFACT_DIR, "training"))
    tag = "%s_%s" % (cfg["normalization"].lower(), cfg["activation"].lower())
    save_loss_curve(result["history"],
                    os.path.join(out_dir, "loss_curve_%s.csv" % tag))
    save_trajectory(result["trajectories"],
                    os.path.join(out_dir, "param_trajectory_%s.csv" % tag))

    # Final finite checks across every parameter and prediction.
    finite_report = []
    for name, params in net.layer_parameters():
        for key, value in params.items():
            if value is not None:
                finite_report.append(check_finite("%s.%s" % (name, key), value))
    pred = net.forward(dataset["extreme"]["features"], record_stability=False)
    finite_report.append(check_finite("extreme_prediction", pred))

    payload = {
        "config": cfg,
        "correlation_log_grad_error_vs_rmse":
            result["correlation_log_grad_error_vs_rmse"],
        "loss_monotonic_non_increasing": result["loss_monotonic_non_increasing"],
        "gradient_noise_injected": result["gradient_noise_injected"],
        "finite_violations": result["finite_violations"],
        "finite_report": finite_report,
        "layer_error_aggregate": result["layer_error_aggregate"],
        "layer_grad_error_rmse_correlation":
            result["layer_grad_error_rmse_correlation"],
        "layer_health_series": result["layer_health_series"],
        "final_gradient_report": {
            "global": result["final_gradient_report"]["global"],
            "forward": result["final_gradient_report"]["forward_error"],
            "per_layer": result["final_gradient_report"]["per_layer"],
        },
        "history": result["history"],
    }
    write_json(os.path.join(out_dir, "training_report_%s.json" % tag), payload)
    text = build_report(result)
    write_text(os.path.join(out_dir, "correlation_report_%s.txt" % tag), text)
    print(text)
    print("\n[train] artifacts written to %s" % out_dir)


if __name__ == "__main__":
    main()
