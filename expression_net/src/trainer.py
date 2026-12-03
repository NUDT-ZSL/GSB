"""End-to-end training loop plus per-epoch gradient-error correlation."""

import numpy as np

from .network import ExpressionNet, mse_loss
from .reference_network import reference_network_grads
from .utils import check_finite, elementwise_error


def rmse(pred, target):
    return float(np.sqrt(np.mean((pred - target) ** 2)))


def _manual_grad_vectors(grads):
    vectors = {}
    for layer_name, layer_grads in grads.items():
        if isinstance(layer_grads, dict):
            for key, value in layer_grads.items():
                if key.startswith("grad_") and value is not None:
                    vectors["%s.%s" % (layer_name, key)] = np.asarray(value)
    return vectors


def gradient_error_report(net, x, target):
    """Compare manual gradients against the independent reverse-mode AD."""
    pred = net.forward(x, record_stability=False)
    manual = net.backward(pred, target)
    reference = reference_network_grads(net, x, target)

    ref_map = reference["grads"]
    per_layer = {}
    manual_vectors = _manual_grad_vectors(manual)
    for name, value in manual_vectors.items():
        # manual key "linear_0.grad_weight" -> reference key "linear_0.weight"
        ref_name = name.replace(".grad_", ".")
        if ref_name not in ref_map:
            continue
        per_layer[name] = elementwise_error(ref_map[ref_name], value)

    ordered_keys = []
    for name, value in manual_vectors.items():
        ref_name = name.replace(".grad_", ".")
        if ref_name in ref_map and ref_map[ref_name].shape == value.shape:
            ordered_keys.append(name)
    ref_vectors = [
        ref_map[name.replace(".grad_", ".")].ravel() for name in ordered_keys
    ]
    manual_stack = np.concatenate(
        [manual_vectors[name].ravel() for name in ordered_keys]
    )
    ref_stack = np.concatenate(ref_vectors) if ref_vectors else manual_stack
    global_stats = elementwise_error(ref_stack, manual_stack)

    # Identify the layer contributing the largest gradient error.
    worst_layer = max(
        per_layer.items(), key=lambda kv: kv[1]["max_abs_error"]
    )[0] if per_layer else None
    return {
        "per_layer": per_layer,
        "global": global_stats,
        "worst_layer": worst_layer,
        "forward_error": elementwise_error(reference["pred"], pred),
    }


def _pearson(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.size < 2 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


def train(cfg, dataset, inject_gradient_noise=False):
    x_train = dataset["train"]["features"]
    y_train = dataset["train"]["targets"]
    x_val = dataset["val"]["features"]
    y_val = dataset["val"]["targets"]
    x_ext = dataset["extreme"]["features"]
    y_ext = dataset["extreme"]["targets"]

    net = ExpressionNet(cfg["n_features"], cfg["hidden_dims"], cfg["n_expr"], cfg)
    epochs = cfg["epochs"]
    base_lr = cfg["learning_rate"]

    history = []
    trajectories = []
    grad_error_series = []
    match_series = []
    finite_violations = []
    layer_health_series = []
    perturbed_match_series = []
    injected_error_series = []

    # A fixed calibration batch keeps per-epoch gradient errors comparable.
    cal_rng = np.random.default_rng(cfg["seed"] + 7)
    cal_idx = cal_rng.choice(x_train.shape[0], size=min(32, x_train.shape[0]),
                             replace=False)
    x_cal, y_cal = x_train[cal_idx], y_train[cal_idx]

    for epoch in range(epochs):
        snapshot = net.snapshot()
        pred = net.forward(x_train)
        loss, _ = mse_loss(pred, y_train)
        grads = net.backward(pred, y_train)

        lr = base_lr
        backtracks = 0
        if cfg.get("backtracking", True):
            for _ in range(cfg.get("max_backtracks", 5)):
                net.load_snapshot(snapshot)
                net.step(grads, lr)
                new_pred = net.forward(x_train, record_stability=False)
                new_loss, _ = mse_loss(new_pred, y_train)
                if np.isfinite(new_loss) and new_loss <= loss:
                    break
                lr *= cfg.get("backtrack_factor", 0.5)
                backtracks += 1
            else:
                net.load_snapshot(snapshot)
                net.step(grads, lr)
        else:
            net.step(grads, lr)

        updated_pred = net.forward(x_train, record_stability=False)
        train_loss, _ = mse_loss(updated_pred, y_train)
        val_pred = net.forward(x_val, record_stability=False)
        val_loss, _ = mse_loss(val_pred, y_val)
        ext_pred = net.forward(x_ext, record_stability=False)
        ext_rmse = rmse(ext_pred, y_ext)

        grad_report = gradient_error_report(net, x_cal, y_cal)
        grad_err = grad_report["global"]["max_abs_error"]
        train_rmse = rmse(updated_pred, y_train)

        # Optional diagnostic: inject a controlled gradient perturbation on the
        # first composite layer to make the gradient-error -> matching-error
        # coupling observable. Off by default so the acceptance run stays exact.
        perturbed_rmse = train_rmse
        injected_magnitude = 0.0
        if inject_gradient_noise:
            probe = ExpressionNet(cfg["n_features"], cfg["hidden_dims"],
                                  cfg["n_expr"], cfg)
            probe.load_snapshot(net.snapshot())
            probe_pred = probe.forward(x_train, record_stability=False)
            probe_grads = probe.backward(probe_pred, y_train)
            noise_rng = np.random.default_rng(cfg["seed"] + epoch)
            target_layer = probe.composites[0].name
            noise = noise_rng.normal(
                0.0, 0.05, size=probe_grads[target_layer]["grad_gamma"].shape
            )
            probe_grads[target_layer]["grad_gamma"] += noise
            injected_magnitude = float(np.linalg.norm(noise))
            probe.step(probe_grads, lr)
            perturbed_pred = probe.forward(x_train, record_stability=False)
            perturbed_rmse = rmse(perturbed_pred, y_train)
        perturbed_match_series.append(perturbed_rmse)
        injected_error_series.append(injected_magnitude)
        grad_error_series.append(grad_err)
        match_series.append(train_rmse)

        # Per-layer health: gradient-error norm plus activation saturation
        # signals, so gradient anomalies can be attributed to a specific layer.
        layer_health = {}
        for composite in net.composites:
            deriv = composite.cache and composite.backward(
                np.ones_like(composite.cache["out"])
            )[composite.name]["activation_deriv"]
            if deriv is not None:
                layer_health[composite.name] = {
                    "mean_activation_deriv": float(np.mean(deriv)),
                    "min_activation_deriv": float(np.min(deriv)),
                    "vanish_fraction": float(np.mean(deriv < composite.grad_floor)),
                }
        for layer_name, stats in grad_report["per_layer"].items():
            layer_health.setdefault(layer_name, {})["grad_abs_error"] = \
                stats["max_abs_error"]
        layer_health_series.append(layer_health)

        history.append({
            "epoch": epoch,
            "learning_rate": lr,
            "backtracks": backtracks,
            "train_loss": train_loss,
            "val_loss": val_loss,
            "train_rmse": train_rmse,
            "extreme_rmse": ext_rmse,
            "grad_max_abs_error": grad_err,
            "grad_worst_layer": grad_report["worst_layer"],
            "forward_max_abs_error": grad_report["forward_error"]["max_abs_error"],
        })

        # Parameter update trajectory (norms per tensor).
        traj = {"epoch": epoch}
        current = net.snapshot()
        for name, params in current.items():
            for key, value in params.items():
                old = snapshot[name][key]
                traj["%s.%s" % (name, key)] = float(np.linalg.norm(value - old))
        trajectories.append(traj)

        for tensor_name, array in [
            ("train_pred", updated_pred), ("grads_input",
             grads[list(grads.keys())[-1]].get("grad_input", updated_pred)),
        ]:
            report = check_finite(tensor_name, array)
            if not report["all_finite"]:
                finite_violations.append({"epoch": epoch, **report})

    if inject_gradient_noise:
        # Coupling between injected gradient error and the extra matching error
        # it induces relative to the clean training trajectory.
        induced_gap = np.array(perturbed_match_series) - np.array(match_series)
        correlation = _pearson(np.array(injected_error_series), induced_gap)
    else:
        correlation = _pearson(
            np.log1p(np.array(grad_error_series)), np.array(match_series)
        )

    # Layer-level association: correlate each layer's gradient-error trajectory
    # with the expression matching error trajectory.
    layer_names = sorted({
        key for record in layer_health_series for key in record
        if "grad_abs_error" in record[key]
    })
    layer_correlation = {}
    for layer_name in layer_names:
        series = [
            record.get(layer_name, {}).get("grad_abs_error", 0.0)
            for record in layer_health_series
        ]
        layer_correlation[layer_name] = _pearson(
                np.log1p(np.array(series)), np.array(match_series)
        )
    monotonic = all(
        history[i]["train_loss"] >= history[i + 1]["train_loss"] - 1e-12
        for i in range(len(history) - 1)
    )
    layer_error_aggregate = _aggregate_layer_errors(history)

    return {
        "net": net,
        "history": history,
        "trajectories": trajectories,
        "finite_violations": finite_violations,
        "correlation_log_grad_error_vs_rmse": correlation,
        "loss_monotonic_non_increasing": monotonic,
        "layer_error_aggregate": layer_error_aggregate,
        "final_gradient_report": grad_report,
        "layer_health_series": layer_health_series,
        "layer_grad_error_rmse_correlation": layer_correlation,
        "gradient_noise_injected": inject_gradient_noise,
        "perturbed_rmse_series": perturbed_match_series,
        "injected_error_series": injected_error_series,
        "induced_rmse_gap_series": (
            np.array(perturbed_match_series) - np.array(match_series)
        ).tolist(),
    }


def _aggregate_layer_errors(history):
    counts = {}
    for record in history:
        layer = record["grad_worst_layer"]
        counts[layer] = counts.get(layer, 0) + 1
    dominant = max(counts.items(), key=lambda kv: kv[1])[0] if counts else None
    return {"worst_layer_epoch_counts": counts, "dominant_layer": dominant}
