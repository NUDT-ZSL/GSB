"""End-to-end reproducible experiment and evidence-bundle writer."""

from __future__ import annotations

from dataclasses import dataclass, field
import csv
import json
import math
from pathlib import Path
import platform
import sys
from typing import Any, Iterable, Mapping

import numpy as np

from .analysis import (
    compare_configuration_runs,
    select_recommendation,
    short_preservation_check,
)
from .config import (
    RopeConfig,
    frequency_base_records,
    pair_frequency_bases,
    pair_group_indices,
    pair_is_protected,
)
from .corpus import (
    DOMAINS,
    build_literature_vocabulary,
    generate_literature_corpus,
)
from .errors import RopeError
from .model import (
    AdamOptimizer,
    MiniTransformer,
    ModelConfig,
    check_block_invariance,
)
from .rope import (
    assert_short_angles_exact,
    compute_rope_angles,
    phase_boundary_records,
    verify_reference,
)
from .training import (
    TrainRunResult,
    detect_degradation_knee,
    train_model,
)


@dataclass
class ExperimentSettings:
    output_dir: Path = Path("results")
    seed: int = 20261204
    original_train_length: int = 128
    target_context_length: int = 512
    scaling_factor: float = 2.0
    head_dim: int = 16
    channel_group_size: int = 2
    protected_group_count: int = 4
    base: float = 10000.0
    scaling_strategy: str = "dynamic_ntk"
    n_layers: int = 2
    n_heads: int = 4
    mlp_dim: int = 128
    model_seed: int = 20261204
    base_steps: int = 24
    extended_steps: int = 48
    learning_rate: float = 2e-3
    batch_order_seed: int = 20261204
    increase_threshold: float = 0.05
    minimum_long_improvement: float = 0.01
    train_samples_per_domain: int = 1
    validation_samples_per_domain: int = 2
    block_size: int = 16
    head_chunk_size: int = 4
    block_tolerance: float = 1e-6
    short_ppl_tolerance: float = 1e-3
    domains: tuple[str, ...] = field(default=DOMAINS)

    @property
    def d_model(self) -> int:
        return int(self.n_heads) * int(self.head_dim)

    def as_dict(self) -> dict[str, Any]:
        return {
            "output_dir": str(self.output_dir),
            "seed": int(self.seed),
            "original_train_length": int(self.original_train_length),
            "target_context_length": int(self.target_context_length),
            "scaling_factor": float(self.scaling_factor),
            "head_dim": int(self.head_dim),
            "channel_group_size": int(self.channel_group_size),
            "protected_group_count": int(self.protected_group_count),
            "base": float(self.base),
            "scaling_strategy": self.scaling_strategy,
            "n_layers": int(self.n_layers),
            "n_heads": int(self.n_heads),
            "d_model": int(self.d_model),
            "mlp_dim": int(self.mlp_dim),
            "model_seed": int(self.model_seed),
            "base_steps": int(self.base_steps),
            "extended_steps": int(self.extended_steps),
            "learning_rate": float(self.learning_rate),
            "batch_order_seed": int(self.batch_order_seed),
            "increase_threshold": float(self.increase_threshold),
            "minimum_long_improvement": float(self.minimum_long_improvement),
            "train_samples_per_domain": int(self.train_samples_per_domain),
            "validation_samples_per_domain": int(
                self.validation_samples_per_domain
            ),
            "block_size": int(self.block_size),
            "head_chunk_size": int(self.head_chunk_size),
            "block_tolerance": float(self.block_tolerance),
            "short_ppl_tolerance": float(self.short_ppl_tolerance),
            "short_ppl_tolerance_kind": "relative",
            "domains": list(self.domains),
        }


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"cannot serialize {type(value)!r}")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=_json_default) + "\n",
        encoding="utf-8",
    )


def write_csv(
    path: Path,
    records: Iterable[Mapping[str, Any]],
    fieldnames: list[str] | None = None,
) -> None:
    records = list(records)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not records:
        path.write_text("", encoding="utf-8")
        return
    names = fieldnames or list(records[0].keys())
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=names)
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    key: (
                        json.dumps(value, ensure_ascii=False)
                        if isinstance(value, (dict, list, tuple))
                        else value
                    )
                    for key, value in record.items()
                }
            )


def _rotary_angle_records(
    config: RopeConfig,
    layer_count: int,
    head_count: int,
    mode: str,
) -> list[dict[str, Any]]:
    angles = compute_rope_angles(
        config, layer_count, head_count, mode=mode
    )
    bases = pair_frequency_bases(config)
    groups = pair_group_indices(config)
    protected = pair_is_protected(config)
    records: list[dict[str, Any]] = []
    for layer in range(int(layer_count)):
        for head in range(int(head_count)):
            for position in range(int(config.target_context_length)):
                for pair in range(int(config.head_dim) // 2):
                    records.append(
                        {
                            "layer": layer,
                            "head": head,
                            "position": position,
                            "channel_pair": pair,
                            "frequency_group": int(groups[pair]),
                            "segment": (
                                "short_protected"
                                if protected[pair]
                                else "long_extrapolation"
                            ),
                            "angle_rad": float(angles[layer, head, position, pair]),
                            "base": float(bases[pair]),
                        }
                    )
    return records


def _write_rope_bundle(
    output: Path,
    config: RopeConfig,
    layer_count: int,
    head_count: int,
) -> dict[str, Any]:
    rope_dir = output / "rope"
    rope_dir.mkdir(parents=True, exist_ok=True)
    frequency_records = frequency_base_records(
        config, layer_count, head_count
    )
    write_csv(rope_dir / "frequency_bases.csv", frequency_records)
    write_json(rope_dir / "scaled_frequency_config.json", config.as_dict())

    baseline_angles = compute_rope_angles(
        config, layer_count, head_count, mode="baseline"
    )
    scaled_angles = compute_rope_angles(
        config, layer_count, head_count, mode="scaled"
    )
    np.savez_compressed(
        rope_dir / "layer_head_rotary_angles.npz",
        baseline_angles=baseline_angles,
        scaled_angles=scaled_angles,
        positions=np.arange(int(config.target_context_length), dtype=np.int64),
    )
    write_csv(
        rope_dir / "rotary_angles.csv",
        _rotary_angle_records(config, layer_count, head_count, "scaled"),
    )
    write_csv(
        rope_dir / "baseline_rotary_angles.csv",
        _rotary_angle_records(config, layer_count, head_count, "baseline"),
    )
    write_csv(
        rope_dir / "phase_boundary_diffs.csv",
        phase_boundary_records(config, layer_count, head_count),
    )
    short_check = assert_short_angles_exact(config, layer_count, head_count)
    reference_check = verify_reference(config, layer_count, head_count)
    write_json(rope_dir / "short_angle_exactness.json", short_check)
    write_json(rope_dir / "independent_reference_check.json", reference_check)
    return {
        "frequency_bases_csv": str(rope_dir / "frequency_bases.csv"),
        "rotary_angles_csv": str(rope_dir / "rotary_angles.csv"),
        "baseline_rotary_angles_csv": str(
            rope_dir / "baseline_rotary_angles.csv"
        ),
        "angle_npz": str(rope_dir / "layer_head_rotary_angles.npz"),
        "phase_boundary_diffs_csv": str(
            rope_dir / "phase_boundary_diffs.csv"
        ),
        "short_angle_exactness": short_check,
        "independent_reference_check": reference_check,
    }


def _run_one_training(
    *,
    name: str,
    initial_state: dict[str, np.ndarray],
    model_config: ModelConfig,
    corpus: Any,
    angles: np.ndarray,
    steps: int,
    settings: ExperimentSettings,
) -> TrainRunResult:
    model = MiniTransformer(model_config)
    model.load_state_dict(initial_state)
    result = train_model(
        model,
        corpus.train,
        corpus.validation,
        angles,
        run_name=name,
        steps=steps,
        learning_rate=settings.learning_rate,
        batch_order_seed=settings.batch_order_seed,
        evaluate_each_step=True,
    )
    run_dir = settings.output_dir / "runs" / name
    write_csv(
        run_dir / "train_loss.csv",
        [
            {
                "step": item["step"],
                "train_loss": item["train_loss"],
                "gradient_norm": item["gradient_norm"],
                "train_sequence_id": item["train_sequence_id"],
                "train_length_band": item["train_length_band"],
                "train_length": item["train_length"],
            }
            for item in result.history
        ],
    )
    step_ppl_records = []
    for item in result.history:
        for band, ppl in item.get("segment_ppl", {}).items():
            step_ppl_records.append(
                {
                    "step": item["step"],
                    "length_band": band,
                    "perplexity": ppl,
                }
            )
    write_csv(run_dir / "step_segment_ppl.csv", step_ppl_records)
    final_records = [
        {
            "length_band": band,
            "perplexity": item["perplexity"],
            "sample_count": item["sample_count"],
            "token_count": item["token_count"],
            "nll": item["nll"],
        }
        for band, item in result.evaluation["by_length"].items()
    ]
    write_csv(run_dir / "final_segment_ppl.csv", final_records)
    domain_records = []
    for band, domains in result.evaluation["by_length_domain"].items():
        for domain, item in domains.items():
            domain_records.append(
                {
                    "length_band": band,
                    "domain": domain,
                    "perplexity": item["perplexity"],
                    "sample_count": item["sample_count"],
                    "token_count": item["token_count"],
                    "nll": item["nll"],
                }
            )
    write_csv(run_dir / "domain_ppl.csv", domain_records)
    write_json(
        run_dir / "run_summary.json",
        {
            "run_name": name,
            "steps": int(steps),
            "angle_mode": (
                "baseline" if name in ("baseline", "steps_only") else "scaled"
            ),
            "final_loss": result.final_loss,
            "segment_ppl": {
                band: item["perplexity"]
                for band, item in result.evaluation["by_length"].items()
            },
            "length_degradation_knee": detect_degradation_knee(
                {
                    band: item["perplexity"]
                    for band, item in result.evaluation["by_length"].items()
                },
                settings.increase_threshold,
            ),
            "per_sequence": result.evaluation["per_sequence"],
        },
    )
    return result


def _one_backward_evidence(
    model: MiniTransformer,
    corpus: Any,
    angles: np.ndarray,
    settings: ExperimentSettings,
) -> dict[str, Any]:
    probe = model.clone()
    sequence = corpus.train[0]
    tokens = np.asarray(sequence.tokens, dtype=np.int64)[None, :]
    loss_before, gradients = probe.loss_and_gradients(
        tokens, angles[:, :, : sequence.length, :]
    )
    gradient_norm = math.sqrt(
        sum(float(np.sum(value * value)) for value in gradients.values())
    )
    optimizer = AdamOptimizer(
        probe.params, learning_rate=settings.learning_rate, clip_norm=1.0
    )
    optimizer.step(gradients)
    loss_after, _ = probe.loss_and_gradients(
        tokens, angles[:, :, : sequence.length, :]
    )
    evidence = {
        "sequence_id": sequence.sequence_id,
        "loss_before_update": float(loss_before),
        "loss_after_update": float(loss_after),
        "loss_change": float(loss_after - loss_before),
        "gradient_norm": float(gradient_norm),
    }
    write_json(settings.output_dir / "one_forward_backward_update.json", evidence)
    return evidence


def run_experiment(settings: ExperimentSettings) -> dict[str, Any]:
    settings.output_dir = Path(settings.output_dir)
    settings.output_dir.mkdir(parents=True, exist_ok=True)

    rope_config = RopeConfig(
        original_train_length=settings.original_train_length,
        target_context_length=settings.target_context_length,
        scaling_factor=settings.scaling_factor,
        head_dim=settings.head_dim,
        channel_group_size=settings.channel_group_size,
        protected_group_count=settings.protected_group_count,
        base=settings.base,
        scaling_strategy=settings.scaling_strategy,
    )
    vocabulary = build_literature_vocabulary(settings.domains)
    corpus = generate_literature_corpus(
        vocabulary,
        settings.original_train_length,
        settings.target_context_length,
        seed=settings.seed,
        domains=settings.domains,
        train_samples_per_domain=settings.train_samples_per_domain,
        validation_samples_per_domain=settings.validation_samples_per_domain,
    )
    corpus_again = generate_literature_corpus(
        vocabulary,
        settings.original_train_length,
        settings.target_context_length,
        seed=settings.seed,
        domains=settings.domains,
        train_samples_per_domain=settings.train_samples_per_domain,
        validation_samples_per_domain=settings.validation_samples_per_domain,
    )
    deterministic_corpus = bool(
        all(
            left.tokens == right.tokens
            for left, right in zip(corpus.sequences, corpus_again.sequences)
        )
    )
    write_json(settings.output_dir / "vocabulary.json", vocabulary.to_dict())
    write_json(
        settings.output_dir / "corpus_manifest.json",
        {
            "seed": corpus.seed,
            "original_train_length": corpus.original_train_length,
            "target_context_length": corpus.target_context_length,
            "band_lengths": dict(corpus.band_lengths),
            "deterministic_regeneration": deterministic_corpus,
            "train": [item.to_dict() for item in corpus.train],
            "validation": [
                item.to_dict(vocabulary) for item in corpus.validation
            ],
        },
    )

    base_angles = compute_rope_angles(
        rope_config, settings.n_layers, settings.n_heads, mode="baseline"
    )
    scaled_angles = compute_rope_angles(
        rope_config, settings.n_layers, settings.n_heads, mode="scaled"
    )
    rope_evidence = _write_rope_bundle(
        settings.output_dir,
        rope_config,
        settings.n_layers,
        settings.n_heads,
    )

    model_config = ModelConfig(
        vocab_size=vocabulary.size,
        n_layers=settings.n_layers,
        n_heads=settings.n_heads,
        head_dim=settings.head_dim,
        d_model=settings.d_model,
        mlp_dim=settings.mlp_dim,
        seed=settings.model_seed,
    )
    initial_model = MiniTransformer(model_config)
    initial_state = initial_model.state_dict()

    block_probe = corpus.validation[0]
    block_tokens = np.asarray(block_probe.tokens, dtype=np.int64)[None, :]
    block_evidence = check_block_invariance(
        initial_model,
        block_tokens,
        scaled_angles[:, :, : block_probe.length, :],
        block_size=settings.block_size,
        head_chunk_size=settings.head_chunk_size,
        tolerance=settings.block_tolerance,
    )
    write_json(settings.output_dir / "block_invariance.json", block_evidence)

    one_step = _one_backward_evidence(
        initial_model, corpus, base_angles, settings
    )

    runs: dict[str, TrainRunResult] = {}
    for name, angle_table, steps in (
        ("baseline", base_angles, settings.base_steps),
        ("scale_only", scaled_angles, settings.base_steps),
        ("steps_only", base_angles, settings.extended_steps),
        ("both", scaled_angles, settings.extended_steps),
    ):
        runs[name] = _run_one_training(
            name=name,
            initial_state=initial_state,
            model_config=model_config,
            corpus=corpus,
            angles=angle_table,
            steps=steps,
            settings=settings,
        )

    comparison = compare_configuration_runs(
        runs["baseline"],
        runs["scale_only"],
        runs["steps_only"],
        runs["both"],
        increase_threshold=settings.increase_threshold,
        minimum_long_improvement=settings.minimum_long_improvement,
    )
    write_json(settings.output_dir / "comparison.json", comparison)
    comparison_records = []
    for name, item in comparison["runs"].items():
        for band, record in item["segment_ppl"].items():
            comparison_records.append(
                {
                    "run_name": name,
                    "steps": item["steps"],
                    "final_loss": item["final_loss"],
                    "length_band": band,
                    "perplexity": record["perplexity"],
                    "sample_count": record["sample_count"],
                    "knee_position": (
                        item["knee"]["knee"]["position"]
                        if item["knee"]["knee"] is not None
                        else "none"
                    ),
                }
            )
    write_csv(
        settings.output_dir / "comparison_by_segment.csv",
        comparison_records,
    )
    factor_records = [
        {"factor": key, "value": value}
        for key, value in comparison["factor_decomposition"].items()
        if isinstance(value, (int, float))
    ]
    write_csv(
        settings.output_dir / "factor_contributions.csv", factor_records
    )
    knee_records = []
    for name, item in comparison["runs"].items():
        knee = item["knee"]["knee"]
        knee_records.append(
            {
                "run_name": name,
                "threshold": item["knee"]["threshold"],
                "degradation_detected": item["knee"]["degradation_detected"],
                "knee_position": knee["position"] if knee else "none",
                "from_band": knee["between"][0] if knee else "none",
                "to_band": knee["between"][1] if knee else "none",
                "relative_increase": (
                    knee["relative_increase"] if knee else float("nan")
                ),
            }
        )
    write_csv(settings.output_dir / "length_degradation_knees.csv", knee_records)

    recommendation = select_recommendation(
        baseline=runs["baseline"],
        scale_only=runs["scale_only"],
        steps_only=runs["steps_only"],
        both=runs["both"],
        scaling_config=rope_config,
        increase_threshold=settings.increase_threshold,
        minimum_long_improvement=settings.minimum_long_improvement,
    )
    if recommendation["ok"]:
        selected_name = recommendation["recommended"]["run_name"]
        selected_run = runs[selected_name]
        matched_control = (
            runs["baseline"] if selected_name == "scale_only" else runs["steps_only"]
        )
        short_check = short_preservation_check(
            candidate_name=selected_name,
            candidate_run=selected_run,
            baseline_run=matched_control,
            config=rope_config,
            short_ppl_tolerance=settings.short_ppl_tolerance,
        )
    else:
        short_check = {
            "ok": False,
            "code": recommendation["code"],
            "field": recommendation["field"],
            "message": recommendation["message"],
            "candidate_checks": recommendation["candidate_checks"],
        }
    recommendation["short_preservation"] = short_check
    write_json(settings.output_dir / "recommendation.json", recommendation)

    # Aggregate step PPL evidence across all runs.
    step_records = []
    for name, run in runs.items():
        for item in run.history:
            for band, ppl in item.get("segment_ppl", {}).items():
                step_records.append(
                    {
                        "run_name": name,
                        "step": item["step"],
                        "length_band": band,
                        "perplexity": ppl,
                        "train_loss": item["train_loss"],
                    }
                )
    write_csv(settings.output_dir / "step_segment_ppl_all_runs.csv", step_records)

    domain_records = []
    segment_records = []
    for name, run in runs.items():
        for band, item in run.evaluation["by_length"].items():
            segment_records.append(
                {
                    "run_name": name,
                    "length_band": band,
                    "perplexity": item["perplexity"],
                    "sample_count": item["sample_count"],
                    "token_count": item["token_count"],
                    "nll": item["nll"],
                }
            )
        for band, domains in run.evaluation["by_length_domain"].items():
            for domain, item in domains.items():
                domain_records.append(
                    {
                        "run_name": name,
                        "length_band": band,
                        "domain": domain,
                        "perplexity": item["perplexity"],
                        "sample_count": item["sample_count"],
                        "token_count": item["token_count"],
                        "nll": item["nll"],
                    }
                )
    write_csv(settings.output_dir / "final_segment_ppl.csv", segment_records)
    write_csv(settings.output_dir / "final_domain_ppl.csv", domain_records)

    acceptance = {
        "environment": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "platform": platform.platform(),
        },
        "short_position_angles_bit_exact": bool(
            rope_evidence["short_angle_exactness"]["ok"]
        ),
        "independent_reference_check": rope_evidence[
            "independent_reference_check"
        ],
        "block_invariance": block_evidence,
        "deterministic_corpus_regeneration": deterministic_corpus,
        "one_forward_backward_update": one_step,
        "short_preservation": short_check,
        "recommendation": recommendation,
        "all_core_checks_pass": bool(
            rope_evidence["short_angle_exactness"]["ok"]
            and rope_evidence["independent_reference_check"]["ok"]
            and block_evidence["ok"]
            and deterministic_corpus
            and short_check.get("ok", False)
        ),
    }
    write_json(settings.output_dir / "acceptance.json", acceptance)
    write_json(
        settings.output_dir / "run_manifest.json",
        {
            "settings": settings.as_dict(),
            "rope_config": rope_config.as_dict(),
            "model_config": model_config.as_dict(),
            "runs": {
                name: {
                    "steps": run.steps,
                    "angle_mode": (
                        "baseline"
                        if name in ("baseline", "steps_only")
                        else "scaled"
                    ),
                }
                for name, run in runs.items()
            },
            "artifacts": rope_evidence,
        },
    )
    return acceptance


def settings_from_namespace(namespace: Any) -> ExperimentSettings:
    values = {
        field_name: getattr(namespace, field_name)
        for field_name in ExperimentSettings.__dataclass_fields__
        if hasattr(namespace, field_name)
    }
    if "output_dir" in values:
        values["output_dir"] = Path(values["output_dir"])
    if "domains" in values and values["domains"]:
        values["domains"] = tuple(values["domains"])
    else:
        values.pop("domains", None)
    return ExperimentSettings(**values)
