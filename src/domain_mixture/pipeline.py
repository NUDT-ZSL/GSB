"""端到端编排：生成、配比决策、课程、训练、对比与确定性校验。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .comparison import compare_runs
from .inventory import build_distribution_report, validate_inventory
from .mixture import build_curriculum, solve_source_weights
from .sampling import aggregate_domain_frequency, empirical_source_frequency
from .synthesis import build_inventory, build_targets, generate_synthetic_corpus
from .training import run_training

DEFAULT_STAGES = 3
DEFAULT_STEPS = 600
DEFAULT_BATCH = 32
DEFAULT_MAX_EPOCHS = 8.0
FREQUENCY_DRAWS = 20000
DEFAULT_LEARNING_RATE = 0.2
DEFAULT_EMBED_DIM = 12
DEFAULT_HIDDEN_DIM = 24


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _source_domain_map(corpus: dict) -> dict:
    return {s["source_id"]: s["domain"] for s in corpus["sources"]}


def _sampling_check(corpus: dict, solution: dict, seed: int) -> dict:
    source_ids = [s["source_id"] for s in corpus["sources"]]
    lookup = {row["source_id"]: row["sampling_weight"] for row in solution["source_weights"]}
    weights = np.array([lookup[sid] for sid in source_ids], dtype=np.float64)
    check = empirical_source_frequency(source_ids, weights, FREQUENCY_DRAWS, seed)
    check["domain_empirical_frequency"] = aggregate_domain_frequency(
        check["per_source"], _source_domain_map(corpus)
    )
    check["domain_target"] = solution["target_domain_share"]
    check["domain_max_abs_error"] = max(
        abs(check["domain_empirical_frequency"][d] - solution["target_domain_share"][d])
        for d in solution["target_domain_share"]
    )
    return check


def run_full_pipeline(
    output_dir: str | Path,
    seed: int = 20261201,
    stages: int = DEFAULT_STAGES,
    total_steps: int = DEFAULT_STEPS,
    batch_size: int = DEFAULT_BATCH,
    max_epochs: float = DEFAULT_MAX_EPOCHS,
) -> dict:
    out = Path(output_dir)
    corpus = generate_synthetic_corpus(seed=seed)
    inventory = build_inventory(corpus)
    targets = build_targets(corpus)
    validate_inventory(inventory, targets)

    baseline_target = targets["baseline"]
    adjusted_target = targets["adjusted"]
    distribution = {
        name: build_distribution_report(inventory, target)
        for name, target in (("baseline", baseline_target), ("adjusted", adjusted_target))
    }

    total_draws = total_steps * batch_size
    baseline_solution = solve_source_weights(
        inventory, baseline_target, total_draws, max_epochs=max_epochs
    )
    adjusted_solution = solve_source_weights(
        inventory, adjusted_target, total_draws, max_epochs=max_epochs
    )

    # 基础配比：原始份额，课程各阶段保持恒定；调整配比：通用 -> 专业渐进。
    baseline_curriculum = build_curriculum(
        inventory, baseline_target, baseline_target, stages, total_steps,
        max_epochs=max_epochs, batch_size=batch_size,
    )
    adjusted_curriculum = build_curriculum(
        inventory, baseline_target, adjusted_target, stages, total_steps,
        max_epochs=max_epochs, batch_size=batch_size,
    )

    mixture_plan = {
        "seed": seed,
        "stages": stages,
        "total_steps": total_steps,
        "batch_size": batch_size,
        "max_epochs": max_epochs,
        "distribution_report": distribution,
        "baseline_weights": baseline_solution,
        "adjusted_weights": adjusted_solution,
        "baseline_curriculum": baseline_curriculum,
        "adjusted_curriculum": adjusted_curriculum,
    }
    sampling_check = {
        "baseline": _sampling_check(corpus, baseline_solution, seed + 1),
        "adjusted": _sampling_check(corpus, adjusted_solution, seed + 1),
    }

    baseline_evidence = run_training(
        corpus,
        baseline_curriculum,
        seed=seed,
        batch_size=batch_size,
        learning_rate=DEFAULT_LEARNING_RATE,
        embed_dim=DEFAULT_EMBED_DIM,
        hidden_dim=DEFAULT_HIDDEN_DIM,
    )
    adjusted_evidence = run_training(
        corpus,
        adjusted_curriculum,
        seed=seed,
        batch_size=batch_size,
        learning_rate=DEFAULT_LEARNING_RATE,
        embed_dim=DEFAULT_EMBED_DIM,
        hidden_dim=DEFAULT_HIDDEN_DIM,
    )
    recommendation = compare_runs(baseline_evidence, adjusted_evidence, seed=seed)

    loss_evidence = {
        "seed": seed,
        "reproducibility": {
            "sampling_seed": seed,
            "model_seed": baseline_evidence["model_seed"],
            "learning_rate": DEFAULT_LEARNING_RATE,
            "embed_dim": DEFAULT_EMBED_DIM,
            "hidden_dim": DEFAULT_HIDDEN_DIM,
            "steps_per_stage": baseline_evidence["steps_per_stage"],
            "total_steps": total_steps,
        },
        "baseline": baseline_evidence,
        "adjusted": adjusted_evidence,
        "recommendation": recommendation,
    }

    write_json(out / "corpus_inventory.json", inventory)
    write_json(out / "target_mix.json", targets)
    write_json(out / "distribution_report.json", distribution)
    write_json(out / "mixture_plan.json", mixture_plan)
    write_json(out / "sampling_check.json", sampling_check)
    write_json(out / "loss_evidence.json", loss_evidence)
    write_json(out / "recommendation_report.json", recommendation)
    return {
        "output_dir": str(out),
        "files": [
            "corpus_inventory.json",
            "target_mix.json",
            "distribution_report.json",
            "mixture_plan.json",
            "sampling_check.json",
            "loss_evidence.json",
            "recommendation_report.json",
        ],
        "recommendation": recommendation["recommendation"]["recommended_mixture"],
    }


def verify_outputs(output_dir: str | Path) -> dict:
    """确定性校验：重新运行流水线并与既有证据逐字节比对。"""
    out = Path(output_dir)
    plan = json.loads((out / "mixture_plan.json").read_text(encoding="utf-8"))
    snapshot_paths = [
        "corpus_inventory.json",
        "target_mix.json",
        "distribution_report.json",
        "mixture_plan.json",
        "sampling_check.json",
        "loss_evidence.json",
        "recommendation_report.json",
    ]
    existing = {name: (out / name).read_text(encoding="utf-8") for name in snapshot_paths}
    run_full_pipeline(
        out,
        seed=plan["seed"],
        stages=plan["stages"],
        total_steps=plan["total_steps"],
        batch_size=plan["batch_size"],
        max_epochs=plan["max_epochs"],
    )
    results = {}
    all_match = True
    for name in snapshot_paths:
        match = (out / name).read_text(encoding="utf-8") == existing[name]
        results[name] = "reproducible" if match else "diverged"
        all_match = all_match and match
    return {"all_reproducible": all_match, "per_file": results}
