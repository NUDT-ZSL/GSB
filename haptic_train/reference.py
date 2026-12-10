from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .parameters import ParameterBundle, load_parameter_bundle
from .schema import parse_samples


def _extract_optimizer_state(optimizer: Any, parameter_order: Sequence[Any]) -> dict[str, np.ndarray]:
    arrays: dict[str, np.ndarray] = {}
    step = 0
    names = ("embedding.weight", "classifier.weight", "classifier.bias")
    for name, parameter in zip(names, parameter_order):
        state = optimizer.state.get(parameter, {})
        if "exp_avg" in state:
            arrays[f"momentum_{name.replace('.', '_')}"] = state["exp_avg"].detach().cpu().numpy().copy()
        if "exp_avg_sq" in state:
            arrays[f"variance_{name.replace('.', '_')}"] = state["exp_avg_sq"].detach().cpu().numpy().copy()
        step_value = state.get("step", 0)
        if hasattr(step_value, "detach"):
            step = int(step_value.detach().cpu().item())
        else:
            step = int(step_value)
    arrays["step"] = np.asarray(step, dtype=np.int64)
    return arrays


def build_reference(
    dataset_dir: str | Path,
    *,
    init_path: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    import torch
    import torch.nn.functional as functional

    dataset = Path(dataset_dir)
    samples_path = dataset / "samples.tsv" if (dataset / "samples.tsv").exists() else dataset
    parameter_path = Path(init_path) if init_path else dataset / "initial_parameters.pt"
    out = Path(output_dir) if output_dir else dataset / "reference"
    out.mkdir(parents=True, exist_ok=True)

    bundle: ParameterBundle = load_parameter_bundle(parameter_path)
    records = parse_samples(
        samples_path,
        vocab_size=bundle.vocab_size,
        num_classes=bundle.num_classes,
    )

    torch.manual_seed(20261211)
    embedding_weight = torch.tensor(
        bundle.parameters["embedding.weight"], dtype=torch.float64, requires_grad=True
    )
    classifier_weight = torch.tensor(
        bundle.parameters["classifier.weight"], dtype=torch.float64, requires_grad=True
    )
    classifier_bias = torch.tensor(
        bundle.parameters["classifier.bias"], dtype=torch.float64, requires_grad=True
    )
    parameters = [embedding_weight, classifier_weight, classifier_bias]
    config = bundle.optimizer_config
    optimizer = torch.optim.Adam(
        parameters,
        lr=float(config.get("lr", 1e-3)),
        betas=tuple(float(value) for value in config.get("betas", (0.9, 0.999))),
        eps=float(config.get("eps", 1e-8)),
        weight_decay=float(config.get("weight_decay", 0.0)),
    )
    if bundle.optimizer_state_dict is not None:
        optimizer.load_state_dict(bundle.optimizer_state_dict)

    valid_tokens: list[int] = []
    bag_offsets: list[int] = []
    nonempty_positions: list[int] = []
    for position, record in enumerate(records):
        valid_indices = [record.indices[p] for p in record.valid_positions]
        if valid_indices:
            bag_offsets.append(len(valid_tokens))
            valid_tokens.extend(valid_indices)
            nonempty_positions.append(position)

    labels = torch.tensor([record.label for record in records], dtype=torch.long)
    weights = torch.tensor([record.weight for record in records], dtype=torch.float64)
    token_tensor = torch.tensor(valid_tokens, dtype=torch.long)
    offset_tensor = torch.tensor(bag_offsets, dtype=torch.long)

    started = time.perf_counter()
    pooled = torch.zeros(len(records), bundle.embedding_dim, dtype=torch.float64)
    if nonempty_positions:
        pooled_nonempty = functional.embedding_bag(
            token_tensor,
            embedding_weight,
            offset_tensor,
            mode="mean",
            include_last_offset=False,
        )
        pooled[torch.tensor(nonempty_positions, dtype=torch.long)] = pooled_nonempty

    logits = pooled @ classifier_weight.t() + classifier_bias
    cross_entropy = functional.cross_entropy(logits, labels, reduction="none")
    total_weight = weights.sum()
    loss = (cross_entropy * weights).sum() / total_weight

    optimizer.zero_grad(set_to_none=True)
    loss.backward()
    gradients = {
        "grad_embedding_weight": embedding_weight.grad.detach().cpu().numpy().copy(),
        "grad_classifier_weight": classifier_weight.grad.detach().cpu().numpy().copy(),
        "grad_classifier_bias": classifier_bias.grad.detach().cpu().numpy().copy(),
    }
    optimizer.step()
    elapsed = time.perf_counter() - started

    updated = {
        "updated_embedding_weight": embedding_weight.detach().cpu().numpy().copy(),
        "updated_classifier_weight": classifier_weight.detach().cpu().numpy().copy(),
        "updated_classifier_bias": classifier_bias.detach().cpu().numpy().copy(),
    }
    optimizer_arrays = _extract_optimizer_state(optimizer, parameters)
    loss_array = cross_entropy.detach().cpu().numpy().copy()

    arrays = {**gradients, **updated, **optimizer_arrays, "loss_sequence": loss_array}
    np.savez(out / "reference_outputs.npz", **arrays)

    report = {
        "format": "haptic-whole-batch-reference/1",
        "samples": str(samples_path),
        "init": str(parameter_path),
        "record_count": len(records),
        "valid_token_count": len(valid_tokens),
        "weighted_loss": float(loss.detach().cpu().item()),
        "elapsed_seconds": elapsed,
        "tensor_files": "reference_outputs.npz",
    }
    (out / "reference_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="生成同一批样本的整批一次 PyTorch 参考结果")
    parser.add_argument("dataset", help="包含 samples.tsv 与 initial_parameters.pt 的目录")
    parser.add_argument("--init", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    report = build_reference(args.dataset, init_path=args.init, output_dir=args.out)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
