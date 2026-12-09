"""Fixed-seed diffraction corpus, reference outputs and batch truth."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .config import (
    MASTER_SEED,
    CorpusSpec,
)
from .delivery import make_delivery_plan, save_delivery_plan
from .io_utils import read_json, read_jsonl, sha256_file, write_json, write_jsonl
from .model import ModelConfig, build_model, load_model, model_manifest, save_model
from .presets import ALL_SPECS, DELIVERY_PLAN_OPTIONS


torch.set_num_threads(1)


def _batch_sizes(spec: CorpusSpec) -> list[int]:
    rng = np.random.Generator(np.random.PCG64(spec.seed + 101))
    if spec.fixed_batch_size is not None:
        sizes = [int(spec.fixed_batch_size) for _ in range(spec.n_batches)]
    else:
        sizes = [
            int(rng.integers(spec.min_batch_size, spec.max_batch_size + 1))
            for _ in range(spec.n_batches)
        ]
    for index in spec.forced_empty_batches:
        if not 0 <= index < spec.n_batches:
            raise ValueError(f"forced empty batch index out of range: {index}")
        sizes[index] = 0
    for index in spec.forced_singleton_batches:
        if not 0 <= index < spec.n_batches:
            raise ValueError(f"forced singleton batch index out of range: {index}")
        sizes[index] = 1
    return sizes


def generate_corpus(spec: CorpusSpec) -> dict[str, Any]:
    spec.validate()
    rng = np.random.Generator(np.random.PCG64(spec.seed))
    sizes = _batch_sizes(spec)
    batches: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    sample_number = 0
    max_valid_length = 0
    max_candidate_count = 0

    for batch_index, batch_size in enumerate(sizes):
        batch_id = f"B{batch_index:03d}"
        sample_ids: list[str] = []
        for _ in range(batch_size):
            if spec.fixed_valid_length is not None:
                valid_length = int(spec.fixed_valid_length)
            elif spec.all_short_max_length is not None:
                valid_length = int(rng.integers(1, spec.all_short_max_length + 1))
            elif rng.random() < spec.short_ratio:
                valid_length = int(rng.integers(1, spec.short_max_length + 1))
            else:
                valid_length = int(rng.integers(
                    spec.min_valid_length, spec.max_valid_length + 1
                ))
            valid_length = max(1, min(int(valid_length), spec.pad_width))
            max_valid_length = max(max_valid_length, valid_length)

            sample_id = f"S{sample_number:06d}"
            sample_number += 1
            sample_ids.append(sample_id)
            intensities = [
                int(value) for value in rng.integers(1, 256, size=valid_length)
            ]
            candidate_count = int(rng.integers(
                spec.candidate_min,
                min(spec.candidate_max, valid_length) + 1,
            ))
            candidate_count = max(1, candidate_count)
            positions = rng.choice(valid_length, size=candidate_count, replace=False)
            positions = [int(value) for value in np.atleast_1d(positions)]
            reflection_indexes = rng.choice(
                16, size=candidate_count, replace=False
            )
            reflection_indexes = [
                int(value) for value in np.atleast_1d(reflection_indexes)
            ]
            candidates = [
                {
                    "reflection_id": f"R{reflection_index:02d}",
                    "reflection_index": reflection_index,
                    "position": position,
                    "rank": rank,
                    "weight": int(rng.integers(1, 4)),
                }
                for rank, (position, reflection_index) in enumerate(
                    zip(positions, reflection_indexes)
                )
            ]
            max_candidate_count = max(max_candidate_count, candidate_count)
            samples.append(
                {
                    "sample_id": sample_id,
                    "batch_id": batch_id,
                    "diffraction_index": int(rng.integers(0, 64)),
                    "valid_length": valid_length,
                    "intensities": intensities,
                    "candidates": candidates,
                }
            )
        batches.append(
            {
                "batch_id": batch_id,
                "batch_index": batch_index,
                "sample_ids": sample_ids,
                "sample_count": len(sample_ids),
            }
        )

    padded_width = max(spec.pad_width, max_valid_length, 1)
    candidate_slots = max(
        spec.candidate_max,
        max_candidate_count,
        spec.candidate_min,
        1,
    )
    return {
        "spec": asdict(spec),
        "seed": spec.seed,
        "padded_width": padded_width,
        "candidate_slots": candidate_slots,
        "total_samples": len(samples),
        "batches": batches,
        "samples": samples,
    }


def _sample_tensors(
    sample: dict[str, Any],
    padded_width: int,
    candidate_slots: int,
) -> dict[str, torch.Tensor]:
    valid_length = int(sample["valid_length"])
    intensity = torch.zeros(1, padded_width, dtype=torch.float32)
    intensity[0, :valid_length] = torch.tensor(
        sample["intensities"], dtype=torch.float32
    )
    valid_mask = torch.zeros(1, padded_width, dtype=torch.bool)
    valid_mask[0, :valid_length] = True

    positions = torch.zeros(1, candidate_slots, dtype=torch.int64)
    reflections = torch.zeros(1, candidate_slots, dtype=torch.int64)
    ranks = torch.zeros(1, candidate_slots, dtype=torch.int64)
    weights = torch.zeros(1, candidate_slots, dtype=torch.float32)
    candidate_mask = torch.zeros(1, candidate_slots, dtype=torch.bool)
    for index, candidate in enumerate(sample["candidates"]):
        positions[0, index] = int(candidate["position"])
        reflections[0, index] = int(candidate["reflection_index"])
        ranks[0, index] = int(candidate["rank"])
        weights[0, index] = float(candidate["weight"])
        candidate_mask[0, index] = True
    return {
        "intensity": intensity,
        "valid_mask": valid_mask,
        "positions": positions,
        "reflections": reflections,
        "ranks": ranks,
        "weights": weights,
        "candidate_mask": candidate_mask,
    }


def reference_sample(
    model,
    sample: dict[str, Any],
    padded_width: int,
    candidate_slots: int,
) -> dict[str, Any]:
    tensors = _sample_tensors(sample, padded_width, candidate_slots)
    with torch.inference_mode():
        embeddings = model.encode(tensors["intensity"], tensors["valid_mask"])
        scores = model.score_candidates(
            embeddings,
            tensors["intensity"],
            tensors["valid_mask"],
            tensors["positions"],
            tensors["reflections"],
            tensors["ranks"],
            tensors["candidate_mask"],
            tensors["weights"],
            amp_enabled=False,
        )
    scores = scores[0, : len(sample["candidates"])]
    candidate_results = []
    total = 0.0
    for candidate, score in zip(sample["candidates"], scores.tolist()):
        value = float(score)
        total += value
        candidate_results.append(
            {
                "reflection_id": candidate["reflection_id"],
                "reflection_index": candidate["reflection_index"],
                "position": candidate["position"],
                "intensity": value,
            }
        )
    return {
        "sample_id": sample["sample_id"],
        "batch_id": sample["batch_id"],
        "valid_intensity_position_count": int(sample["valid_length"]),
        "candidate_position_count": len(sample["candidates"]),
        "candidate_reflections": candidate_results,
        "candidate_intensities": {
            item["reflection_id"]: item["intensity"] for item in candidate_results
        },
        "total_intensity": float(total),
    }


def build_batch_truth(
    corpus: dict[str, Any],
    reference_records: list[dict[str, Any]],
) -> dict[str, Any]:
    by_batch: dict[str, list[dict[str, Any]]] = {
        str(batch["batch_id"]): [] for batch in corpus["batches"]
    }
    for record in reference_records:
        by_batch[str(record["batch_id"])].append(record)

    truth: dict[str, Any] = {}
    for batch in corpus["batches"]:
        batch_id = str(batch["batch_id"])
        totals: dict[str, float] = {}
        valid_positions = 0
        candidate_positions = 0
        total_intensity = 0.0
        for record in by_batch[batch_id]:
            valid_positions += int(record["valid_intensity_position_count"])
            candidate_positions += int(record["candidate_position_count"])
            total_intensity += float(record["total_intensity"])
            for reflection_id, value in record["candidate_intensities"].items():
                totals[reflection_id] = totals.get(reflection_id, 0.0) + float(value)
        truth[batch_id] = {
            "batch_id": batch_id,
            "sample_count": len(by_batch[batch_id]),
            "valid_intensity_position_count": valid_positions,
            "candidate_position_count": candidate_positions,
            "candidate_reflection_totals": dict(sorted(totals.items())),
            "total_candidate_intensity": float(total_intensity),
        }
    return {
        "batches": truth,
        "sample_count": sum(item["sample_count"] for item in truth.values()),
        "valid_intensity_position_count": sum(
            item["valid_intensity_position_count"] for item in truth.values()
        ),
        "candidate_position_count": sum(
            item["candidate_position_count"] for item in truth.values()
        ),
        "total_candidate_intensity": sum(
            item["total_candidate_intensity"] for item in truth.values()
        ),
    }


def generate_dataset(
    spec: CorpusSpec,
    data_dir: str | Path,
    *,
    model: Any | None = None,
    model_config: ModelConfig | None = None,
) -> dict[str, Any]:
    root = Path(data_dir) / "datasets" / spec.name
    root.mkdir(parents=True, exist_ok=True)
    corpus = generate_corpus(spec)
    write_jsonl(root / "corpus.jsonl", corpus["samples"])
    write_json(root / "batches.json", corpus["batches"])

    model = model or build_model(model_config or ModelConfig(weight_seed=MASTER_SEED))
    model.eval()
    save_model(root / "model.pt", model, model_config or ModelConfig(weight_seed=MASTER_SEED))
    write_json(root / "model_manifest.json", model_manifest(model, model_config))

    reference_records: list[dict[str, Any]] = []
    for sample in corpus["samples"]:
        reference_records.append(
            reference_sample(
                model,
                sample,
                corpus["padded_width"],
                corpus["candidate_slots"],
            )
        )
    write_jsonl(root / "reference.jsonl", reference_records)
    truth = build_batch_truth(corpus, reference_records)
    write_json(root / "batch_truth.json", truth)

    # The snapshot files are part of the reproducible input, not run-time
    # bookkeeping.  They are shared by every split/window configuration.
    plan_index: list[dict[str, Any]] = []
    for option in DELIVERY_PLAN_OPTIONS:
        plan = make_delivery_plan(
            corpus["samples"],
            seed=int(option["seed"]),
            duplicate_ratio=float(option["duplicate_ratio"]),
            shuffle=bool(option["shuffle"]),
        )
        plan["corpus_name"] = spec.name
        plan["corpus_seed"] = spec.seed
        plan["plan_name"] = option["name"]
        save_delivery_plan(root, plan)
        plan_index.append(
            {
                "name": option["name"],
                "seed": int(option["seed"]),
                "shuffle": bool(option["shuffle"]),
                "duplicate_ratio": float(option["duplicate_ratio"]),
                "file": f"delivery_plans/delivery_{int(option['seed'])}.json",
                "duplicate_count": plan["duplicate_count"],
            }
        )
    write_json(root / "delivery_index.json", plan_index)

    write_json(root / "corpus_manifest.json", {
        "name": spec.name,
        "seed": spec.seed,
        "spec": asdict(spec),
        "padded_width": corpus["padded_width"],
        "candidate_slots": corpus["candidate_slots"],
        "total_samples": corpus["total_samples"],
        "batch_count": len(corpus["batches"]),
        "empty_batch_count": sum(
            1 for batch in corpus["batches"] if batch["sample_count"] == 0
        ),
        "files": {
            "corpus": "corpus.jsonl",
            "batches": "batches.json",
            "reference": "reference.jsonl",
            "batch_truth": "batch_truth.json",
            "model": "model.pt",
        },
    })
    manifest = {
        "dataset": spec.name,
        "root": str(root),
        "sha256": {
            "corpus": sha256_file(root / "corpus.jsonl"),
            "reference": sha256_file(root / "reference.jsonl"),
            "batch_truth": sha256_file(root / "batch_truth.json"),
            "model": sha256_file(root / "model.pt"),
        },
    }
    write_json(root / "generation_manifest.json", manifest)
    return {
        "name": spec.name,
        "root": str(root),
        "sample_count": corpus["total_samples"],
        "batch_count": len(corpus["batches"]),
        "padded_width": corpus["padded_width"],
        "candidate_slots": corpus["candidate_slots"],
        "reference_count": len(reference_records),
        "manifest": manifest,
    }


def generate_default_datasets(data_dir: str | Path) -> dict[str, Any]:
    root = Path(data_dir)
    shared_model = build_model(ModelConfig(weight_seed=MASTER_SEED))
    shared_config = ModelConfig(weight_seed=MASTER_SEED)
    datasets = {}
    for spec in ALL_SPECS:
        datasets[spec.name] = generate_dataset(
            spec, root, model=shared_model, model_config=shared_config
        )
    summary = {
        "seed": MASTER_SEED,
        "datasets": datasets,
        "delivery_plans": list(DELIVERY_PLAN_OPTIONS),
    }
    write_json(root / "generation_manifest.json", summary)
    return summary


def load_dataset(data_dir: str | Path, name: str) -> dict[str, Any]:
    root = Path(data_dir) / "datasets" / name
    manifest_path = root / "corpus_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"dataset manifest not found: {manifest_path}")
    manifest = read_json(manifest_path)
    samples = read_jsonl(root / "corpus.jsonl")
    batches = read_json(root / "batches.json")
    reference = read_jsonl(root / "reference.jsonl")
    batch_truth = read_json(root / "batch_truth.json")
    return {
        "name": name,
        "root": root,
        "manifest": manifest,
        "generation_manifest": (
            read_json(root / "generation_manifest.json")
            if (root / "generation_manifest.json").exists() else {}
        ),
        "samples": samples,
        "batches": batches,
        "reference": reference,
        "batch_truth": batch_truth,
        "padded_width": int(manifest["padded_width"]),
        "candidate_slots": int(manifest["candidate_slots"]),
        "model_path": root / "model.pt",
    }


def load_model_for_dataset(dataset: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    return load_model(dataset["model_path"])
