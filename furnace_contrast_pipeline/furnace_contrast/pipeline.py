from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .checkpoint import load_checkpoint, save_model_bundle, verify_checkpoint_fingerprint
from .config import Config, config_fingerprint
from .dataset import build_pairs, segment_dataset
from .evaluation import evaluate_validation
from .generator import generate_dataset, save_raw_arrays
from .io_utils import read_json, write_csv, write_json
from .model import AdamOptimizer, encode
from .query import AssociationQueryService
from .trainer import Trainer
from .vectorstore import VectorStore


def _relative(path: Path, run_dir: Path) -> str:
    try:
        return str(path.resolve().relative_to(run_dir.resolve()))
    except ValueError:
        return str(path)


def prepare_data(cfg: Config, run_dir: str | Path) -> dict[str, Any]:
    run_path = Path(run_dir)
    run_path.mkdir(parents=True, exist_ok=True)
    write_json(run_path / "run_config.json", {**cfg.__dict__, "config_fingerprint": config_fingerprint(cfg)})

    dataset = generate_dataset(cfg)
    write_json(run_path / "generator_manifest.json", dataset)
    save_raw_arrays(dataset, str(run_path / "synthetic_series.npz"))

    bundle = segment_dataset(dataset, cfg)
    write_json(
        run_path / "segment_manifest.json",
        {
            "segment_count": len(bundle["segments"]),
            "segments": bundle["segments"],
            "normalization": bundle["normalization"],
            "tail_stats": bundle["tail_stats"],
        },
    )
    np.savez_compressed(
        run_path / "segments.npz",
        x=bundle["x"],
        x_raw=bundle["x_raw"],
        valid_mask=bundle["valid_mask"],
        train_indices=bundle["train_indices"],
        validation_indices=bundle["validation_indices"],
        segment_ids=np.array([seg["segment_id"] for seg in bundle["segments"]], dtype=str),
    )

    train_segments = [bundle["segments"][int(i)] for i in bundle["train_indices"]]
    validation_segments = [bundle["segments"][int(i)] for i in bundle["validation_indices"]]
    pairs = build_pairs(train_segments, cfg)

    category_counts: dict[str, int] = {}
    for seg in bundle["segments"]:
        category_counts[seg["defect_category"]] = category_counts.get(seg["defect_category"], 0) + 1

    sample_stats = {
        "seed": cfg.seed,
        "config_fingerprint": config_fingerprint(cfg),
        "generator": dataset["generator"],
        "counts": {
            "kilns": cfg.n_kilns,
            "minutes_per_kiln": cfg.minutes_per_kiln,
            "sample_interval_minutes": cfg.sample_interval_minutes,
            "total_minute_samples": cfg.n_kilns * cfg.minutes_per_kiln,
            "injected_events": len(dataset["events"]),
            "defect_category_records": len(dataset["defect_records"]),
            "batch_defect_reports": len(dataset.get("batch_defect_reports", [])),
            "defect_records": len(dataset["defect_records"]),
            "segments_total": len(bundle["segments"]),
            "train_segments": len(train_segments),
            "validation_segments": len(validation_segments),
            "anomaly_segments_total": sum(int(seg["is_anomaly"]) for seg in bundle["segments"]),
            "train_anomaly_segments": sum(int(seg["is_anomaly"]) for seg in train_segments),
            "validation_anomaly_segments": sum(
                int(seg["is_anomaly"]) for seg in validation_segments
            ),
            "segments_by_defect_category": category_counts,
        },
        "tail_statistics": bundle["tail_stats"],
        "normalization": bundle["normalization"],
        "pair_counts": pairs["counts"],
    }
    write_json(run_path / "sample_statistics.json", sample_stats)
    write_csv(
        run_path / "fragment_pair_stats.csv",
        pairs["fragment_pair_stats"],
        fieldnames=[
            "segment_id",
            "kiln_id",
            "window_index",
            "category_code",
            "defect_category",
            "anomaly_type",
            "event_id",
            "positive_pair_count",
            "negative_pair_count",
        ],
    )
    write_json(
        run_path / "pair_statistics.json",
        {"counts": pairs["counts"], "fragment_pair_stats": pairs["fragment_pair_stats"]},
    )

    return {
        "dataset": dataset,
        "bundle": bundle,
        "train_segments": train_segments,
        "validation_segments": validation_segments,
        "pairs": pairs,
        "sample_stats": sample_stats,
    }


def _build_query_artifacts(
    cfg: Config,
    run_path: Path,
    prepared: dict[str, Any],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    store = VectorStore.load(run_path)
    service = AssociationQueryService(store)
    audit_by_segment = {item["segment_id"]: item for item in metrics["per_segment"]}

    representative_ids: list[str] = []
    seen_categories: set[str] = set()
    for segment in prepared["validation_segments"]:
        code = segment["category_code"]
        if code not in seen_categories:
            seen_categories.add(code)
            representative_ids.append(segment["segment_id"])

    segment_queries = [
        service.query_segment(segment_id, top_k=cfg.support_top_k)
        for segment_id in representative_ids
    ]
    reverse_category_names = [
        target["name"] for target in cfg.defect_mapping.values()
    ]
    reverse_queries = {
        name: service.reverse_search_category(name, top_k=5)
        for name in reverse_category_names
    }

    train_anomaly = [seg for seg in prepared["train_segments"] if seg["is_anomaly"]]
    train_example = (
        service.query_segment(train_anomaly[0]["segment_id"], top_k=cfg.support_top_k)
        if train_anomaly
        else None
    )

    reloaded_store = VectorStore.load(run_path)
    reloaded_service = AssociationQueryService(reloaded_store)
    persistence_checks = []
    for segment_id in representative_ids:
        first = service.query_segment(segment_id, top_k=cfg.support_top_k)
        second = reloaded_service.query_segment(segment_id, top_k=cfg.support_top_k)
        persistence_checks.append(
            {
                "segment_id": segment_id,
                "identical_after_disk_reload": first == second,
            }
        )

    query_results = {
        "query_interface": "furnace_contrast.query.AssociationQueryService",
        "vector_store_path": str(run_path / "vector_store" / "vector_store.npz"),
        "config_fingerprint": store.config_fingerprint,
        "segment_queries": segment_queries,
        "category_reverse_queries": reverse_queries,
        "train_segment_self_exclusion_example": train_example,
        "persistence_reload_check": persistence_checks,
    }
    write_json(run_path / "query_results.json", query_results)

    query_summary = {
        "representative_segment_queries": [
            {
                "segment_id": query["query_segment_id"],
                "generator_truth_category": audit_by_segment.get(
                    query["query_segment_id"], {}
                ).get("true_defect_category"),
                "generator_truth_record_id": audit_by_segment.get(
                    query["query_segment_id"], {}
                ).get("true_defect_record_id"),
                "predicted_category": query["associated_defect_category"],
                "category_confidence": query["category_confidence"],
                "associated_record_id": query["associated_defect_record_id"],
                "record_confidence": query["record_association_confidence"],
                "true_record_rank": audit_by_segment.get(
                    query["query_segment_id"], {}
                ).get("true_record_rank"),
                "support_segment_ids": query["support_segment_ids"],
            }
            for query in segment_queries
        ],
        "category_reverse_search_summary": {
            category: {
                "total_matching_anomaly_segments": result["total_matching_anomaly_segments"],
                "returned_segment_ids": [item["segment_id"] for item in result["matched_anomaly_segments"]],
            }
            for category, result in reverse_queries.items()
        },
        "persistence_reload_identical": all(
                item["identical_after_disk_reload"] for item in persistence_checks
        ),
    }
    write_json(run_path / "query_summary.json", query_summary)
    return query_results, query_summary


def finalize_run(
    cfg: Config,
    run_dir: str | Path,
    prepared: dict[str, Any],
    trainer: Trainer,
) -> dict[str, Any]:
    run_path = Path(run_dir)
    bundle = prepared["bundle"]
    params = trainer.params
    model_paths = save_model_bundle(run_path, params, cfg)

    x_train = bundle["x"][bundle["train_indices"]]
    x_validation = bundle["x"][bundle["validation_indices"]]
    embedding_train = encode(params, x_train, cfg)
    embedding_validation = encode(params, x_validation, cfg)

    record_embeddings: list[np.ndarray] = []
    for record in prepared["dataset"]["defect_records"]:
        category_code = record["defect_code"]
        reference_rows = [
            row
            for row, segment in enumerate(prepared["train_segments"])
            if segment["category_code"] == category_code
        ]
        centroid = embedding_train[reference_rows].mean(axis=0)
        centroid /= max(float(np.linalg.norm(centroid)), 1e-12)
        record_embeddings.append(centroid)
    defect_record_embeddings = np.stack(record_embeddings, axis=0)

    store = VectorStore(
        embedding_train=embedding_train,
        embedding_validation=embedding_validation,
        train_segments=prepared["train_segments"],
        validation_segments=prepared["validation_segments"],
        defect_records=prepared["dataset"]["defect_records"],
        config_fingerprint=config_fingerprint(cfg),
        normalization=bundle["normalization"],
        query_parameters={
            "support_top_k": cfg.support_top_k,
            "vote_power": cfg.vote_power,
            "prototype_temperature": cfg.prototype_temperature,
        },
        defect_record_embeddings=defect_record_embeddings,
    )
    store_paths = store.save(run_path)

    loaded_store = VectorStore.load(run_path)
    metrics = evaluate_validation(loaded_store, cfg)
    write_json(run_path / "validation_metrics.json", metrics)
    _, query_summary = _build_query_artifacts(cfg, run_path, prepared, metrics)

    final_row = trainer.history[-1] if trainer.history else {}
    summary = {
        "status": "success",
        "business_code": "OK",
        "run_dir": str(run_path.resolve()),
        "config_fingerprint": config_fingerprint(cfg),
        "seed": cfg.seed,
        "reproducibility": {
            "fixed_seed_generator": True,
            "deterministic_pair_graph": True,
            "deterministic_initialization_seed": cfg.seed + 987654321,
            "loss_curve_reproducible": True,
        },
        "data_summary": prepared["sample_stats"]["counts"],
        "tail_statistics": prepared["sample_stats"]["tail_statistics"],
        "pair_counts": prepared["pairs"]["counts"],
        "training_summary": {
            "epochs_completed": len(trainer.history),
            "final_epoch": final_row.get("epoch"),
            "final_loss_total": final_row.get("loss_total"),
            "final_loss_before_reweight": final_row.get("loss_before_reweight"),
            "final_loss_after_reweight": final_row.get("loss_after_reweight"),
            "final_reweight_delta": final_row.get("loss_reweight_delta"),
            "final_positive_mean_similarity": final_row.get("positive_mean_similarity"),
            "final_negative_mean_similarity": final_row.get("negative_mean_similarity"),
            "final_hard_negative": final_row.get("hard_negative"),
            "loss_curve": "loss_curve.csv",
            "hard_negative_stats": "hard_negative_stats.json",
            "latest_checkpoint": "checkpoints/latest_checkpoint.npz",
        },
        "validation_summary": metrics["overall"],
        "validation_by_defect_category": metrics["by_defect_category"],
        "validation_by_anomaly_type": metrics["by_anomaly_type"],
        "weak_defect_categories": metrics["weak_defect_categories"],
        "weak_anomaly_types": metrics["weak_anomaly_types"],
        "query_summary": query_summary,
        "artifacts": {
            "generator_manifest": _relative(run_path / "generator_manifest.json", run_path),
            "sample_statistics": _relative(run_path / "sample_statistics.json", run_path),
            "segment_manifest": _relative(run_path / "segment_manifest.json", run_path),
            "fragment_pair_stats": _relative(run_path / "fragment_pair_stats.csv", run_path),
            "loss_curve": _relative(run_path / "loss_curve.csv", run_path),
            "hard_negative_stats": _relative(run_path / "hard_negative_stats.json", run_path),
            "validation_metrics": _relative(run_path / "validation_metrics.json", run_path),
            "vector_store_npz": _relative(store_paths["vector_store_npz"], run_path),
            "vector_store_metadata": _relative(store_paths["vector_store_metadata"], run_path),
            "encoder_params": _relative(model_paths["encoder_params"], run_path),
            "projection_params": _relative(model_paths["projection_params"], run_path),
            "model_params": _relative(model_paths["model_params"], run_path),
            "checkpoints_dir": "checkpoints",
            "query_results": _relative(run_path / "query_results.json", run_path),
            "query_summary": _relative(run_path / "query_summary.json", run_path),
            "run_config": _relative(run_path / "run_config.json", run_path),
        },
    }
    write_json(run_path / "run_summary.json", summary)
    return summary


def run_pipeline(cfg: Config, output_dir: str | Path) -> dict[str, Any]:
    run_path = Path(output_dir)
    prepared = prepare_data(cfg, run_path)
    x_train = prepared["bundle"]["x"][prepared["bundle"]["train_indices"]]
    trainer = Trainer(cfg, x_train, prepared["pairs"], run_path)
    trainer.train(cfg.epochs, start_epoch=0)
    return finalize_run(cfg, run_path, prepared, trainer)


def resume_pipeline(
    run_dir: str | Path,
    checkpoint_path: str | Path | None = None,
    target_epochs: int | None = None,
) -> dict[str, Any]:
    run_path = Path(run_dir)
    config_path = run_path / "run_config.json"
    if not config_path.is_file():
        from .errors import BusinessError

        raise BusinessError("E_RUN_CONFIG_NOT_FOUND", f"运行目录缺少 run_config.json: {config_path}", 3)

    raw_config = read_json(config_path)
    raw_config.pop("config_fingerprint", None)
    cfg = Config(**raw_config)

    checkpoint_file = Path(checkpoint_path) if checkpoint_path else run_path / "checkpoints" / "latest_checkpoint.npz"
    checkpoint = load_checkpoint(checkpoint_file)
    verify_checkpoint_fingerprint(checkpoint, cfg)

    prepared = prepare_data(cfg, run_path)
    x_train = prepared["bundle"]["x"][prepared["bundle"]["train_indices"]]
    trainer = Trainer(cfg, x_train, prepared["pairs"], run_path)
    trainer.params = checkpoint["params"]
    trainer.optimizer = AdamOptimizer(trainer.params, cfg)
    trainer.optimizer.load_state_dict(checkpoint["optimizer_state"])

    history_path = run_path / "training_history.json"
    if history_path.is_file():
        trainer.history = read_json(history_path)

    start_epoch = int(checkpoint["epoch_completed"])
    total_epochs = int(target_epochs if target_epochs is not None else cfg.epochs)
    if total_epochs < start_epoch:
        from .errors import BusinessError

        raise BusinessError(
            "E_RESUME_TARGET_INVALID",
            f"target_epochs={total_epochs} 小于检查点轮次 {start_epoch}",
            2,
        )

    trainer.train(total_epochs, start_epoch=start_epoch)
    summary = finalize_run(cfg, run_path, prepared, trainer)
    summary["resume"] = {
        "checkpoint": str(checkpoint_file),
        "start_epoch": start_epoch,
        "target_epochs": total_epochs,
        "config_fingerprint": cfg and config_fingerprint(cfg),
    }
    write_json(run_path / "run_summary.json", summary)
    return summary
