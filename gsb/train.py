from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import resource
import time
from typing import Any, Mapping

import numpy as np

from .config import GraphConfig, TrainingConfig, load_config
from .data import (
    ComponentDataset,
    load_dataset_npz,
    make_synthetic_dataset,
    split_dataset,
)
from .diagnostics import GradientMonitor, health_record, write_anomalies
from .gradcheck import run_gradient_check_on_batch, write_gradient_check
from .metrics import format_report, summarize_confusion, write_metrics_bundle
from .model import Batch, GraphModel, init_params, parameter_specs
from .ops import weighted_ce_with_scale


class AdamW:
    def __init__(self, params: Mapping[str, np.ndarray], config: TrainingConfig):
        self.config = config
        self.m = {name: np.zeros_like(value) for name, value in params.items()}
        self.v = {name: np.zeros_like(value) for name, value in params.items()}
        self.t = 0

    def step(self, params: dict[str, np.ndarray], grads: Mapping[str, np.ndarray]) -> None:
        self.t += 1
        cfg = self.config
        bias_correction1 = 1.0 - cfg.beta1**self.t
        bias_correction2 = 1.0 - cfg.beta2**self.t
        warmup = min(1.0, self.t / max(1, cfg.warmup_steps))
        lr = cfg.learning_rate * warmup
        for name, grad in grads.items():
            self.m[name] *= cfg.beta1
            self.m[name] += (1.0 - cfg.beta1) * grad
            self.v[name] *= cfg.beta2
            self.v[name] += (1.0 - cfg.beta2) * grad * grad
            m_hat = self.m[name] / bias_correction1
            v_hat = self.v[name] / bias_correction2
            params[name] *= 1.0 - lr * cfg.weight_decay
            params[name] -= lr * m_hat / (np.sqrt(v_hat) + cfg.adam_eps)


def class_balance_weights(
    labels: np.ndarray, num_classes: int, power: float
) -> np.ndarray:
    counts = np.bincount(labels, minlength=num_classes).astype(np.float64)
    counts = np.maximum(counts, 1.0)
    weights = counts ** (-power)
    mean_weight = float(np.mean(weights[labels]))
    if mean_weight <= 0:
        return np.ones(num_classes, dtype=np.float64)
    return weights / mean_weight


def _rss_mib() -> float:
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            pages = int(handle.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024.0**2)
    except (OSError, IndexError, ValueError):
        return float("nan")


def _peak_rss_mib() -> float:
    try:
        with open("/proc/self/status", "r", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("VmHWM:"):
                    return float(line.split()[1]) / 1024.0
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


class EpochBatchSampler:
    def __init__(self, labels: np.ndarray, batch_size: int, seed: int):
        self.labels = labels
        self.batch_size = batch_size
        self.rng = np.random.default_rng(seed)
        self.epoch = -1
        self.order = np.zeros(0, dtype=np.int64)
        self.cursor = 0
        self.offset = 0

    def next(self) -> np.ndarray:
        parts: list[np.ndarray] = []
        remaining = self.batch_size
        while remaining:
            if self.cursor >= self.order.size:
                self.epoch += 1
                self.order = self.rng.permutation(self.labels.size)
                self.cursor = 0
            take = min(remaining, self.order.size - self.cursor)
            parts.append(self.order[self.cursor : self.cursor + take])
            self.cursor += take
            remaining -= take
        return np.concatenate(parts)


def chunks_for_size(size: int, requested: int) -> list[tuple[int, int]]:
    if requested <= 0:
        return [(0, size)]
    return [(start, min(start + requested, size)) for start in range(0, size, requested)]


def train_step(
    model: GraphModel,
    params: dict[str, np.ndarray],
    batch: Batch,
    sample_weights: np.ndarray,
    graph: GraphConfig,
    train_cfg: TrainingConfig,
) -> tuple[float, dict[str, np.ndarray], dict[str, Any], float, float]:
    grads = model.empty_gradients(params)
    total_loss = 0.0
    forward_seconds = 0.0
    backward_seconds = 0.0
    route_counts = np.zeros(graph.num_routes, dtype=np.int64)
    masked_leak_sq = 0.0
    batch_size = len(batch)
    scale_all = sample_weights / float(batch_size)
    for start, stop in chunks_for_size(batch_size, train_cfg.chunk_size):
        chunk = batch.slice(start, stop)
        scale = scale_all[start:stop]
        t0 = time.perf_counter()
        logits, cache = model.forward(params, chunk)
        loss, grad_logits = weighted_ce_with_scale(logits, chunk.y, scale)
        forward_seconds += time.perf_counter() - t0
        t0 = time.perf_counter()
        chunk_grads, diagnostics = model.backward(params, cache, grad_logits)
        for name in grads:
            grads[name] += chunk_grads[name]
        backward_seconds += time.perf_counter() - t0
        total_loss += loss
        route_counts += diagnostics["route_counts"]
        masked_leak_sq += diagnostics["masked_leak_norm"] ** 2
    diagnostics = {
        "route_counts": route_counts,
        "masked_leak_norm": float(np.sqrt(masked_leak_sq)),
    }
    return total_loss, grads, diagnostics, forward_seconds, backward_seconds


def predict_dataset(
    model: GraphModel,
    params: Mapping[str, np.ndarray],
    dataset: ComponentDataset,
    batch_size: int = 512,
) -> tuple[np.ndarray, np.ndarray]:
    predictions: list[np.ndarray] = []
    logits_parts: list[np.ndarray] = []
    for start in range(0, len(dataset), batch_size):
        stop = min(start + batch_size, len(dataset))
        indices = np.arange(start, stop)
        logits, _ = model.forward(params, dataset.batch(indices))
        predictions.append(np.argmax(logits, axis=1))
        logits_parts.append(logits)
    return np.concatenate(predictions), np.concatenate(logits_parts)


def evaluate(
    model: GraphModel,
    params: Mapping[str, np.ndarray],
    dataset: ComponentDataset,
    num_classes: int,
    out_dir: Path | None = None,
    class_names: list[str] | None = None,
):
    predictions, _ = predict_dataset(model, params, dataset)
    if out_dir is None:
        from .metrics import confusion_matrix

        return summarize_confusion(confusion_matrix(dataset.y, predictions, num_classes))
    return write_metrics_bundle(
        out_dir,
        dataset.y,
        predictions,
        dataset.state,
        num_classes,
        class_names,
    )


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)


def run_training(
    graph: GraphConfig,
    train_cfg: TrainingConfig,
    train_data: ComponentDataset,
    val_data: ComponentDataset,
    output_dir: str | Path,
    initial_params: Mapping[str, np.ndarray] | None = None,
    class_names: list[str] | None = None,
    dataset_stats: Mapping[str, Any] | None = None,
    do_gradient_check: bool = True,
    weights_source: str | None = None,
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    class_names = class_names or [f"material_{i}" for i in range(graph.num_classes)]
    params = init_params(graph, seed=train_cfg.seed, initial=initial_params)
    np.savez_compressed(out / "initial_weights.npz", **params)
    _write_json(out / "graph_config.json", graph.to_dict())
    _write_json(out / "training_config.json", train_cfg.to_dict())
    if dataset_stats is not None:
        _write_json(out / "dataset_stats.json", dataset_stats)

    model = GraphModel(graph)
    weights = class_balance_weights(train_data.y, graph.num_classes, train_cfg.balance_power)
    np.savez_compressed(
        out / "class_weights.npz",
        class_weights=weights,
        class_names=np.asarray(class_names),
    )
    optimizer = AdamW(params, train_cfg)
    sampler = EpochBatchSampler(train_data.y, train_cfg.batch_size, train_cfg.seed + 99)
    monitor = GradientMonitor(
        parameter_specs(graph),
        spike_factor=train_cfg.grad_spike_factor,
        num_routes=graph.num_routes,
    )

    gradient_result: dict[str, Any] | None = None
    if do_gradient_check:
        # The independent finite-difference reference is evaluated at the exact
        # initial weights and on a deterministic local mini-batch.
        check_size = min(8, len(train_data))
        check_indices = np.arange(check_size)
        check_batch = train_data.batch(check_indices)
        check_scale = weights[check_batch.y] / float(check_size)
        gradient_result = run_gradient_check_on_batch(
            graph, params, check_batch, check_scale, coordinate_count=260
        )
        write_gradient_check(out / "gradient_check.json", gradient_result)

    ledger_path = out / "training_ledger.csv"
    jsonl_path = out / "training_ledger.jsonl"
    anomalies_path = out / "gradient_anomalies.jsonl"
    if anomalies_path.exists():
        anomalies_path.unlink()
    anomalies_path.touch()
    history: list[dict[str, Any]] = []
    with ledger_path.open("w", encoding="utf-8", newline="") as csv_handle, jsonl_path.open(
        "w", encoding="utf-8"
    ) as jsonl_handle:
        writer = csv.writer(csv_handle)
        writer.writerow(
            [
                "step",
                "loss",
                "lr",
                "forward_ms",
                "backward_ms",
                "backward_forward_ratio",
                "rss_mib",
                "peak_rss_mib",
                "grad_norm",
                "masked_leak_norm",
                "repeated_routes",
                "absent_routes",
                "missing_geometry_samples",
                "missing_material_tokens",
                "anomaly_count",
            ]
        )
        for step in range(1, train_cfg.steps + 1):
            indices = sampler.next()
            batch = train_data.batch(indices)
            sample_weights = weights[batch.y]
            loss, grads, grad_diag, forward_seconds, backward_seconds = train_step(
                model, params, batch, sample_weights, graph, train_cfg
            )
            health = monitor.scan(grads, batch, grad_diag)
            if health.anomalies:
                write_anomalies(anomalies_path, step, health.anomalies)
            optimizer.step(params, grads)

            ratio = backward_seconds / max(forward_seconds, 1e-12)
            lr = train_cfg.learning_rate * min(1.0, step / max(1, train_cfg.warmup_steps))
            record = {
                "step": step,
                "loss": float(loss),
                "lr": float(lr),
                "forward_ms": forward_seconds * 1000.0,
                "backward_ms": backward_seconds * 1000.0,
                "backward_forward_ratio": float(ratio),
                "rss_mib": float(_rss_mib()),
                "peak_rss_mib": float(_peak_rss_mib()),
                **health_record(step, health),
            }
            writer.writerow(
                [
                    record["step"],
                    f"{record['loss']:.10g}",
                    f"{record['lr']:.10g}",
                    f"{record['forward_ms']:.6f}",
                    f"{record['backward_ms']:.6f}",
                    f"{record['backward_forward_ratio']:.6f}",
                    f"{record['rss_mib']:.3f}",
                    f"{record['peak_rss_mib']:.3f}",
                    f"{record['grad_norm']:.10g}",
                    f"{record['masked_leak_norm']:.10g}",
                    json.dumps(record["repeated_routes"]),
                    json.dumps(record["absent_routes"]),
                    record["missing_geometry_samples"],
                    record["missing_material_tokens"],
                    record["anomaly_count"],
                ]
            )
            csv_handle.flush()
            jsonl_handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            jsonl_handle.flush()

            if step % train_cfg.eval_every == 0 or step == train_cfg.steps:
                summary = evaluate(
                    model, params, val_data, graph.num_classes, class_names=class_names
                )
                history.append(
                    {
                        "step": step,
                        "macro_f1": summary.macro_f1,
                        "min_recall": summary.min_class_recall,
                        "accuracy": summary.accuracy,
                        "loss": float(loss),
                    }
                )
                print(
                    f"step {step:4d} loss={loss:.4f} macro_f1={summary.macro_f1:.4f} "
                    f"min_recall={summary.min_class_recall:.4f}"
                )
                if step == train_cfg.steps:
                    np.savez_compressed(out / "final_weights.npz", **params)

        _write_json(out / "validation_history.json", history)

    predictions, _ = predict_dataset(model, params, val_data)
    final_summary = write_metrics_bundle(
        out,
        val_data.y,
        predictions,
        val_data.state,
        graph.num_classes,
        class_names,
    )
    np.savez_compressed(out / "final_weights.npz", **params)
    print(format_report(final_summary))

    records = []
    with jsonl_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            records.append(json.loads(line))
    steady = records[min(train_cfg.warmup_steps, len(records)) :]
    if not steady:
        steady = records
    mean_forward = float(np.mean([row["forward_ms"] for row in steady]))
    mean_backward = float(np.mean([row["backward_ms"] for row in steady]))
    mean_ratio = mean_backward / max(mean_forward, 1e-12)
    peak_rss = float(max(row["peak_rss_mib"] for row in records))
    if mean_ratio <= 1.8 and peak_rss <= 700.0:
        resource_rule = "bwd<=1.8x forward and peak_rss<=700MiB"
        resource_pass = True
    elif peak_rss <= 480.0 and mean_ratio <= 3.2:
        resource_rule = "peak_rss<=480MiB and bwd<=3.2x forward"
        resource_pass = True
    elif peak_rss <= 620.0 and mean_ratio <= 2.4:
        resource_rule = "peak_rss<=620MiB and bwd<=2.4x forward"
        resource_pass = True
    else:
        resource_rule = "no allowed resource combination"
        resource_pass = False

    metrics_ok = final_summary.macro_f1 >= 0.80 and final_summary.min_class_recall >= 0.72
    early_ok = any(row["macro_f1"] >= 0.78 for row in history)
    first_078_step = next(
        (int(row["step"]) for row in history if row["macro_f1"] >= 0.78), None
    )
    grad_ok = bool(gradient_result["pass"]) if gradient_result is not None else False
    resource_summary = {
        "steps": len(records),
        "warmup_steps_excluded": min(train_cfg.warmup_steps, len(records)),
        "mean_forward_ms": mean_forward,
        "mean_backward_ms": mean_backward,
        "mean_backward_forward_ratio": mean_ratio,
        "peak_rss_mib": peak_rss,
        "resource_rule": resource_rule,
        "resource_pass": resource_pass,
        "final_macro_f1": final_summary.macro_f1,
        "final_min_class_recall": final_summary.min_class_recall,
        "num_classes": graph.num_classes,
        "class_names": class_names,
        "classes_merged": False,
        "metrics_pass": metrics_ok,
        "f1_0_78_by_step_600": early_ok,
        "first_macro_f1_0_78_step": first_078_step,
        "gradient_check_pass": grad_ok,
        "gradient_check_coordinates": (
            None if gradient_result is None else gradient_result["coordinate_checks"]
        ),
        "gradient_check_max_relative_error": (
            None if gradient_result is None else gradient_result["max_relative_error"]
        ),
        "chunk_gradient_max_relative_error": (
            None
            if gradient_result is None
            else max(gradient_result["chunk_gradient_relative_error"].values())
        ),
        "masked_input_zero": (
            None if gradient_result is None else gradient_result["masked_input_zero"]
        ),
        "absent_route_rows_zero": (
            None if gradient_result is None else gradient_result["absent_route_rows_zero"]
        ),
        "overall_pass": bool(metrics_ok and early_ok and grad_ok and resource_pass),
        "weights_source": weights_source,
    }
    _write_json(out / "resource_summary.json", resource_summary)
    _write_json(out / "acceptance_summary.json", resource_summary)
    print(json.dumps(resource_summary, indent=2, ensure_ascii=False))
    return resource_summary


def _load_initial_weights(path: str | Path | None) -> dict[str, np.ndarray] | None:
    if path is None:
        return None
    with np.load(path, allow_pickle=False) as data:
        return {key: data[key] for key in data.files}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train the compact custom-backward component graph")
    parser.add_argument("--config", type=str, default=None, help="JSON graph + training config")
    parser.add_argument("--data", type=str, default=None, help="NPZ feature table")
    parser.add_argument("--weights", type=str, default=None, help="NPZ initial weights")
    parser.add_argument("--out", type=str, default="artifacts/demo")
    parser.add_argument("--steps", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--chunk-size", type=int, default=None)
    parser.add_argument("--total-samples", type=int, default=30_000)
    parser.add_argument("--val-fraction", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--no-gradcheck", action="store_true")
    parser.add_argument("--save-data", type=str, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    graph, train_cfg = load_config(args.config)
    override = train_cfg.to_dict()
    if args.steps is not None:
        override["steps"] = args.steps
    if args.batch_size is not None:
        override["batch_size"] = args.batch_size
    if args.chunk_size is not None:
        override["chunk_size"] = args.chunk_size
    elif args.batch_size is not None:
        override["chunk_size"] = args.batch_size
    if args.seed is not None:
        override["seed"] = args.seed
    if override != train_cfg.to_dict():
        train_cfg = TrainingConfig(**override)

    dataset_stats: dict[str, Any] = {}
    class_names: list[str] | None = None
    if args.data:
        dataset, graph, metadata = load_dataset_npz(args.data, graph)
        train_data, val_data = split_dataset(dataset, graph, args.val_fraction, train_cfg.seed)
        dataset_stats = {
            **metadata,
            "source": args.data,
            "train_samples": len(train_data),
            "val_samples": len(val_data),
            "train_class_counts": np.bincount(train_data.y, minlength=graph.num_classes).tolist(),
            "val_class_counts": np.bincount(val_data.y, minlength=graph.num_classes).tolist(),
        }
        class_names = metadata.get("class_names")
    else:
        train_data, val_data, dataset_stats = make_synthetic_dataset(
            graph,
            total_samples=args.total_samples,
            val_fraction=args.val_fraction,
            seed=train_cfg.seed,
        )
    if args.save_data:
        Path(args.save_data).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            args.save_data,
            x_tokens=train_data.x,
            token_mask=train_data.token_mask,
            view_mask=train_data.view_mask,
            route_index=train_data.route_index,
            y=train_data.y,
            state=train_data.state,
            missing_geometry=train_data.missing_geometry,
            missing_material=train_data.missing_material,
            sample_id=train_data.sample_id,
            graph_config=np.asarray(json.dumps(graph.to_dict())),
        )
        print(f"wrote train split to {args.save_data}")

    initial = _load_initial_weights(args.weights)
    result = run_training(
        graph,
        train_cfg,
        train_data,
        val_data,
        args.out,
        initial_params=initial,
        class_names=class_names,
        dataset_stats=dataset_stats,
        do_gradient_check=not args.no_gradcheck,
        weights_source=args.weights,
    )
    return 0 if result["overall_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
