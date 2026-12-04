"""End-to-end deterministic distillation, quantization and adjudication pipeline."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import __version__
from .adapters import build_all_adapters, load_adapter_library, save_adapter
from .benchmark import compression_report, time_inference
from .data import (
    build_all_splits,
    combined_training_arrays,
    split_from_jsonable,
    split_to_jsonable,
    validation_arrays,
)
from .errors import RecordIncompleteError, RunIdMissingError, RunNotFoundError
from .evaluate import accuracy_loss_table, evaluate_all
from .model import build_base_model
from .quantize import quant_config_from_json, quantize_student
from .student import build_student
from .teachers import (
    build_ensemble_training_targets,
    temperature_entropy_check,
)
from .verdict import build_verdict
from .vocab import DOMAINS

RUN_FILES = {
    "manifest": "manifest.json",
    "config_snapshot": "config_snapshot.json",
    "baseline": "baseline.json",
    "training_log": "training_log.json",
    "entropy_check": "entropy_check.json",
    "quantization_errors": "quantization_errors.json",
    "accuracy_comparison": "accuracy_comparison.json",
    "size_and_inference": "size_and_inference.json",
    "verdict": "verdict.json",
    "student_state": "student_state.json",
}


def utc_timestamp() -> str:
    """Return a fixed-format UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path: Path, payload: dict) -> None:
    """Write JSON deterministically with sorted keys."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)


def read_json(path: Path) -> dict:
    """Read a JSON file."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def validate_config(config: dict) -> None:
    """Fail fast on missing top-level configuration sections."""
    required_sections = (
        "seed",
        "data",
        "student",
        "adapter",
        "distillation",
        "training",
        "quantization",
        "thresholds",
        "benchmark",
    )
    missing = [section for section in required_sections if section not in config]
    if missing:
        raise ValueError(f"configuration missing sections: {missing}")
    for domain in DOMAINS:
        if domain not in config["distillation"]["routing_weights"]:
            raise ValueError(f"missing routing weights for domain {domain}")
        if domain not in config["thresholds"]:
            raise ValueError(f"missing thresholds for domain {domain}")


def persist_splits(splits: dict, samples_dir: Path) -> dict:
    """Persist deterministic training and validation samples by domain."""
    paths = {"train": {}, "val": {}}
    for split_name in ("train", "val"):
        for domain in DOMAINS:
            payload = split_to_jsonable(splits[split_name][domain])
            path = samples_dir / f"{split_name}_{domain}.json"
            write_json(path, payload)
            paths[split_name][domain] = str(path)
    return paths


def load_persisted_splits(samples_dir: Path) -> dict:
    """Reload deterministic splits from the samples directory."""
    splits = {"train": {}, "val": {}}
    for split_name in ("train", "val"):
        for domain in DOMAINS:
            payload = read_json(samples_dir / f"{split_name}_{domain}.json")
            splits[split_name][domain] = split_from_jsonable(payload)
    return splits


def baseline_records(adapters: dict, base, validation: dict) -> dict:
    """Evaluate adapter baselines on the three labeled validation sets."""
    from .evaluate import evaluate_adapter

    records = {}
    for domain in DOMAINS:
        metrics = evaluate_adapter(domain, adapters[domain], base, validation[domain])
        records[domain] = {
            "validation_set_id": f"val-{domain}",
            "adapter_id": adapters[domain]["adapter_id"],
            "rank": adapters[domain]["rank"],
            "alpha": adapters[domain]["alpha"],
            "target_modules": adapters[domain]["target_modules"],
            "metrics": metrics,
        }
    return records


def run_pipeline(config: dict, run_id: str, workspace: Path) -> dict:
    """Execute the complete workflow and persist every required artifact."""
    validate_config(config)
    workspace = Path(workspace)
    runs_dir = workspace / "runs"
    run_dir = runs_dir / run_id
    if run_dir.exists():
        raise FileExistsError(f"run id already exists: {run_id}")
    run_dir.mkdir(parents=True)

    adapters_dir = workspace / "adapters"
    samples_dir = workspace / "samples"
    adapters_dir.mkdir(exist_ok=True)
    samples_dir.mkdir(exist_ok=True)

    # 1. Deterministic data and LoRA adapter library.
    splits = build_all_splits(config)
    sample_paths = persist_splits(splits, samples_dir)
    base = build_base_model(
        hidden_dim=int(config["base_model"]["hidden_dim"]),
        embed_dim=int(config["base_model"]["embed_dim"]),
        seed=int(config["base_model"]["seed"]),
    )
    adapters = build_all_adapters(splits, base, config["adapter"])
    adapter_paths = {}
    for domain, adapter in adapters.items():
        path = save_adapter(adapter, adapters_dir / f"lora-{domain}.json")
        adapter_paths[domain] = str(path)

    validation = validation_arrays(splits)
    baseline = baseline_records(adapters, base, validation)
    write_json(run_dir / RUN_FILES["baseline"], baseline)

    # 2. Teacher ensemble and temperature entropy property.
    arrays = combined_training_arrays(splits)
    temperature = float(config["distillation"]["temperature"])
    ensemble = build_ensemble_training_targets(
        arrays, base, adapters, config["distillation"]["routing_weights"], temperature
    )
    entropy_temperatures = [
        float(item) for item in config["distillation"]["entropy_check_temperatures"]
    ]
    entropy_check = temperature_entropy_check(
        arrays["contexts"][: config["distillation"]["entropy_check_sample_limit"]],
        base,
        adapters,
        config["distillation"]["routing_weights"]["current"],
        entropy_temperatures,
        domain_ids=arrays["domain_idx"][
            : config["distillation"]["entropy_check_sample_limit"]
        ],
    )
    write_json(run_dir / RUN_FILES["entropy_check"], entropy_check)

    # 3. Low-rank student training with separated soft and hard losses.
    student = build_student(base, config)
    training_result = student.train(
        contexts=arrays["contexts"],
        hard_labels=arrays["labels"],
        soft_labels=ensemble["soft_labels"],
        domain_idx=arrays["domain_idx"],
        config=config,
    )
    training_payload = {
        "seed": int(config["seed"]),
        "sample_order": "fixed_permutation_from_seed",
        "routing_weights": ensemble["routing"],
        "temperature": temperature,
        **training_result,
    }
    write_json(run_dir / RUN_FILES["training_log"], training_payload)
    write_json(run_dir / RUN_FILES["student_state"], {"params": student.state_dict()})

    # 4. Block-wise int8 quantization with immediate dequantization checks.
    qcfg = quant_config_from_json(config)
    quantized_bundle = quantize_student(student, qcfg)
    write_json(
        run_dir / RUN_FILES["quantization_errors"],
        {
            "config": quantized_bundle["config"],
            "tensors": quantized_bundle["reports"],
        },
    )

    # 5. Unified validation comparison and loss attribution.
    evaluation = evaluate_all(
        adapters, base, student, validation, quantized_bundle["dequant_state"]
    )
    loss_table = accuracy_loss_table(evaluation)
    accuracy_payload = {
        "raw_metrics": evaluation,
        "loss_table": loss_table,
        "validation_set_ids": {domain: f"val-{domain}" for domain in DOMAINS},
    }
    write_json(run_dir / RUN_FILES["accuracy_comparison"], accuracy_payload)

    # 6. Footprint, compression and same-process repeated inference timing.
    compression = compression_report(adapters, base, student, quantized_bundle)
    timing_cfg = config["benchmark"]
    timing_batch = validation["current"]["contexts"][: int(timing_cfg["batch_size"])]
    timing_domains = validation["current"]["domain_ids"][
        : int(timing_cfg["batch_size"])
    ]
    timing = time_inference(
        timing_batch,
        student,
        quantized_bundle["dequant_state"],
        domain_ids=timing_domains,
        repeats=int(timing_cfg["repeats"]),
        warmup=int(timing_cfg["warmup"]),
    )
    size_and_inference = {
        "compression": compression,
        "inference_timing": timing,
    }
    write_json(run_dir / RUN_FILES["size_and_inference"], size_and_inference)

    # 7. Threshold adjudication.
    verdict = build_verdict(config, loss_table, compression)
    write_json(run_dir / RUN_FILES["verdict"], verdict)

    manifest = {
        "run_id": run_id,
        "created_utc": utc_timestamp(),
        "tool_version": __version__,
        "config_path": str(workspace / "config" / "run_config.json"),
        "sample_paths": sample_paths,
        "adapter_paths": adapter_paths,
        "files": RUN_FILES,
        "record_complete": True,
    }
    write_json(run_dir / RUN_FILES["manifest"], manifest)
    write_json(run_dir / RUN_FILES["config_snapshot"], config)
    return {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "manifest": manifest,
        "verdict": verdict,
    }


def check_run_complete(run_dir: Path) -> None:
    """Ensure all persisted records required for review are present and valid."""
    missing = []
    for logical_name, filename in RUN_FILES.items():
        path = run_dir / filename
        if not path.exists() or path.stat().st_size == 0:
            missing.append({"record": logical_name, "file": filename})
    if missing:
        raise RecordIncompleteError(
            "运行记录不完整，拒绝读取",
            {"run_dir": str(run_dir), "missing": missing},
        )
    manifest = read_json(run_dir / RUN_FILES["manifest"])
    if not manifest.get("record_complete"):
        raise RecordIncompleteError(
            "manifest 未标记 record_complete，拒绝读取",
            {"run_dir": str(run_dir)},
        )


def read_run(run_id: str | None, workspace: Path) -> dict:
    """Load and verify a complete run directory by run identifier."""
    if not run_id:
        raise RunIdMissingError("缺少运行标识 run_id，无法读取运行记录")
    run_dir = Path(workspace) / "runs" / run_id
    if not run_dir.exists() or not run_dir.is_dir():
        raise RunNotFoundError(
            "运行标识不存在",
            {"run_id": run_id, "expected_dir": str(run_dir)},
        )
    check_run_complete(run_dir)
    payload = {"run_id": run_id, "run_dir": str(run_dir), "records": {}}
    for logical_name, filename in RUN_FILES.items():
        payload["records"][logical_name] = read_json(run_dir / filename)
    return payload


def reload_adapter_library(workspace: Path) -> dict:
    """Load persisted adapters through the repository adapter library API."""
    return load_adapter_library(Path(workspace) / "adapters")


__all__ = [
    "RUN_FILES",
    "run_pipeline",
    "read_run",
    "check_run_complete",
    "write_json",
    "read_json",
    "validate_config",
]
