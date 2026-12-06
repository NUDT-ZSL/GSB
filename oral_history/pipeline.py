"""End-to-end deterministic oral-history retrieval pipeline."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import config_fingerprint, data_model_fingerprint
from .evaluation import compare_configurations
from .generator import corpus_bytes, generate_corpus, write_corpus
from .index import EmbeddingIndex
from .model import DualTowerEncoder
from .pairs import build_pairs
from .tokenizer import token_records
from .training import evaluate_retrieval, train_configuration
from .utils import append_jsonl, dump_json, safe_float


def _write_loss_outputs(
    output_dir: Path,
    all_histories: list[dict[str, Any]],
) -> None:
    dump_json(output_dir / "loss_curves.json", all_histories)
    with (output_dir / "loss_curve.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "configuration",
                "dimension",
                "temperature",
                "epoch",
                "loss",
                "loss_before_reweight",
                "loss_after_reweight",
                "loss_change",
                "positive_mean_similarity",
                "hard_selected_count",
                "same_place_diff_person_share",
                "same_person_diff_event_share",
                "pseudo_negative_pairs_filtered",
            ],
        )
        writer.writeheader()
        for item in all_histories:
            for row in item["history"]:
                stats = row["hard_negative_stats"]
                writer.writerow(
                    {
                        "configuration": item["configuration_id"],
                        "dimension": item["dimension"],
                        "temperature": item["temperature"],
                        "epoch": row["epoch"],
                        "loss": row["loss"],
                        "loss_before_reweight": row["loss_before_reweight"],
                        "loss_after_reweight": row["loss_after_reweight"],
                        "loss_change": row["loss_change"],
                        "positive_mean_similarity": row["positive_mean_similarity"],
                        "hard_selected_count": stats["selected_count"],
                        "same_place_diff_person_share": stats["selected_shares"][
                            "same_place_diff_person"
                        ],
                        "same_person_diff_event_share": stats["selected_shares"][
                            "same_person_diff_event"
                        ],
                        "pseudo_negative_pairs_filtered": stats[
                            "pseudo_negative_pairs_filtered"
                        ],
                    }
                )


def run_pipeline(
    config: dict[str, Any],
    output_override: str | Path | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_override or config["output_dir"]).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path = output_dir / "config_snapshot.json"
    dump_json(config_path, config)

    corpus = generate_corpus(config)
    write_corpus(corpus, output_dir)
    generated_bytes = corpus_bytes(corpus)
    if hashlib.sha256(generated_bytes).hexdigest() != corpus["manifest"]["content_sha256"]:
        raise RuntimeError("generated corpus content hash did not match its manifest")

    max_length = int(config["data"]["max_length"])
    train_texts = [
        row["text"] for row in corpus["paragraphs"] if row["split"] == "train"
    ]
    vocab, paragraph_token_rows, entry_token_rows, vocab_sha = token_records(
        corpus["paragraphs"],
        corpus["entries"],
        [*train_texts, *[row["text"] for row in corpus["entries"]]],
        max_length=max_length,
        min_frequency=int(config["data"]["min_frequency"]),
    )
    append_jsonl(output_dir / "token_sequences.jsonl", paragraph_token_rows)
    append_jsonl(output_dir / "entry_token_sequences.jsonl", entry_token_rows)
    dump_json(
        output_dir / "vocabulary.json",
        {
            "vocab": vocab,
            "vocab_size": len(vocab),
            "vocab_sha256": vocab_sha,
            "max_length": max_length,
            "segmentation_rule": "NFKC; remove fixed filler phrases; Chinese character / alphanumeric run / punctuation",
            "special_tokens": ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[TRUNC]"],
        },
    )
    truncation = {
        "paragraph_samples": len(paragraph_token_rows),
        "entry_samples": len(entry_token_rows),
        "paragraphs_truncated": sum(1 for row in paragraph_token_rows if row["truncated"]),
        "entries_truncated": sum(1 for row in entry_token_rows if row["truncated"]),
        "max_token_count": max(
            [row["token_count"] for row in paragraph_token_rows]
            + [row["token_count"] for row in entry_token_rows]
        ),
    }
    dump_json(output_dir / "tokenization_summary.json", truncation)

    pair_rows, pair_summary = build_pairs(corpus["paragraphs"], corpus["entries"])
    pair_summary["pseudo_negative_similarity_threshold"] = float(
        config["training"]["pseudo_negative_similarity_threshold"]
    )
    append_jsonl(output_dir / "sample_pairs.jsonl", pair_rows)
    dump_json(output_dir / "pair_summary.json", pair_summary)

    train_paragraphs = [row for row in corpus["paragraphs"] if row["split"] == "train"]
    val_paragraphs = [row for row in corpus["paragraphs"] if row["split"] == "val"]
    test_paragraphs = [row for row in corpus["paragraphs"] if row["split"] == "test"]
    entry_token_ids = np.asarray(
        [row["token_ids"] for row in entry_token_rows], dtype=np.int64
    )
    paragraph_token_ids = np.asarray(
        [row["token_ids"] for row in paragraph_token_rows], dtype=np.int64
    )
    paragraph_row_by_id = {row["paragraph_id"]: row for row in paragraph_token_rows}
    val_token_ids = np.asarray(
        [paragraph_row_by_id[row["paragraph_id"]]["token_ids"] for row in val_paragraphs],
        dtype=np.int64,
    )
    test_token_ids = np.asarray(
        [paragraph_row_by_id[row["paragraph_id"]]["token_ids"] for row in test_paragraphs],
        dtype=np.int64,
    )

    all_histories: list[dict[str, Any]] = []
    trained_models: dict[str, tuple[DualTowerEncoder, list[dict[str, Any]]]] = {}
    for dimension in [int(value) for value in config["training"]["dimensions"]]:
        for temperature in [float(value) for value in config["training"]["temperatures"]]:
            configuration_id = f"dim{dimension}-temp{temperature:.3f}"
            model, history = train_configuration(
                config,
                dimension,
                temperature,
                train_paragraphs,
                val_paragraphs,
                corpus["entries"],
                paragraph_token_rows,
                entry_token_rows,
                vocab,
            )
            trained_models[configuration_id] = (model, history)
            all_histories.append(
                {
                    "configuration_id": configuration_id,
                    "dimension": dimension,
                    "temperature": temperature,
                    "history": history,
                }
            )
            dump_json(output_dir / f"history_{configuration_id}.json", history)

    _write_loss_outputs(output_dir, all_histories)
    selected = compare_configurations(all_histories)
    selected_history = trained_models[selected["configuration_id"]][1]
    selected_model = trained_models[selected["configuration_id"]][0]
    selected["validation"] = selected_history[-1]["validation"]
    selected["final_training"] = selected_history[-1]
    selected["hard_negative_summary"] = selected_history[-1]["hard_negative_stats"]
    selected["temperature"] = float(selected["temperature"])
    selected["dimensions"] = int(selected["dimensions"])
    selected["tower_parameter_sharing"] = "none"
    selected["shared_vocabulary"] = True
    dump_json(output_dir / "evaluation.json", {"model_selection": selected, "all_configurations": [
        {
            "configuration_id": row["configuration_id"],
            "dimension": row["dimension"],
            "temperature": row["temperature"],
            "final_loss": row["history"][-1]["loss"],
            "positive_mean_similarity": row["history"][-1]["positive_mean_similarity"],
            "validation": row["history"][-1]["validation"],
        }
        for row in all_histories
    ]})
    dump_json(output_dir / "selected_config.json", selected)
    dump_json(
        output_dir / "hard_negative_stats.json",
        {
            "configuration_id": selected["configuration_id"],
            "pseudo_negative_similarity_threshold": selected[
                "hard_negative_summary"
            ]["pseudo_negative_threshold"],
            "final_epoch": selected["final_training"]["epoch"],
            **selected["hard_negative_summary"],
        },
    )

    fingerprint = data_model_fingerprint(config, selected, vocab_sha)
    model_metadata = {
        "configuration_id": selected["configuration_id"],
        "dimension": selected["dimensions"],
        "temperature": selected["temperature"],
        "max_length": max_length,
        "vocab": vocab,
        "vocab_sha256": vocab_sha,
        "config_fingerprint": fingerprint,
        "seed": config["seed"],
    }
    model_path = output_dir / "index" / "model.npz"
    selected_model.save(model_path, model_metadata)

    validation_metrics = selected_history[-1]["validation"]
    test_metrics = evaluate_retrieval(
        selected_model,
        test_paragraphs,
        corpus["entries"],
        test_token_ids,
        entry_token_ids,
        pseudo_threshold=float(
            config["training"]["pseudo_negative_similarity_threshold"]
        ),
    )
    dump_json(
        output_dir / "evaluation.json",
        {
            "model_selection": selected,
            "selected_validation": validation_metrics,
            "selected_test": test_metrics,
            "all_configurations": [
                {
                    "configuration_id": row["configuration_id"],
                    "dimension": row["dimension"],
                    "temperature": row["temperature"],
                    "final_loss": row["history"][-1]["loss"],
                    "positive_mean_similarity": row["history"][-1][
                        "positive_mean_similarity"
                    ],
                    "validation": row["history"][-1]["validation"],
                }
                for row in all_histories
            ],
        },
    )

    index = EmbeddingIndex.build(
        output_dir / config["retrieval"]["index_dir"],
        selected_model,
        corpus["entries"],
        entry_token_ids,
        fingerprint,
        top_k=int(config["retrieval"]["top_k"]),
        metadata={
            "configuration_id": selected["configuration_id"],
            "model_file": "model.npz",
        },
    )
    candidate_records: list[dict[str, Any]] = []
    for paragraph in val_paragraphs:
        record = index.query(
            selected_model,
            paragraph["text"],
            fingerprint,
            related_entry_ids=paragraph["related_entry_ids"],
        )
        record["query_paragraph_id"] = paragraph["paragraph_id"]
        record["split"] = "val"
        candidate_records.append(record)
    append_jsonl(output_dir / "candidates.jsonl", candidate_records)

    run_summary = {
        "seed": config["seed"],
        "config_fingerprint": config_fingerprint(config, selected),
        "data_model_fingerprint": fingerprint,
        "generation_content_sha256": corpus["manifest"]["content_sha256"],
        "generated_payload_sha256": hashlib.sha256(generated_bytes).hexdigest(),
        "vocab_sha256": vocab_sha,
        "selected_configuration": selected["configuration_id"],
        "selected_dimension": selected["dimensions"],
        "selected_temperature": selected["temperature"],
        "shared_vocabulary": True,
        "tower_parameter_sharing": "none",
        "validation_top1": validation_metrics["top1"],
        "validation_top5": validation_metrics["top5"],
        "test_top1": test_metrics["top1"],
        "test_top5": test_metrics["top5"],
        "loss_sequence_selected": [
            row["loss"] for row in selected_history
        ],
        "outputs": {
            "samples": "paragraphs.jsonl",
            "catalogue_entries": "entries.jsonl",
            "sources": "sources.jsonl",
            "pairs": "sample_pairs.jsonl",
            "loss_curve": "loss_curve.csv",
            "hard_negative_stats": "hard_negative_stats.json",
            "evaluation": "evaluation.json",
            "candidates": "candidates.jsonl",
            "index_records": "index/paragraph_records.jsonl",
        },
    }
    dump_json(output_dir / "run_summary.json", run_summary)
    return {
        "output_dir": str(output_dir),
        "summary": run_summary,
        "selected": selected,
        "model": selected_model,
        "index": index,
        "corpus": corpus,
        "tokenization": {
            "vocab": vocab,
            "paragraphs": paragraph_token_rows,
            "entries": entry_token_rows,
        },
    }

