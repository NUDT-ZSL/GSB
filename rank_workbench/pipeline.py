"""End-to-end offline re-ranking pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .audit import build_review_queue
from .db import (
    deterministic_run_id,
    input_hashes,
    persist_run,
)
from .evaluation import evaluate_strata
from .ingest import matched_document_records, prepare_dataset
from .io_utils import write_json, write_jsonl
from .propensity import estimate_propensities, propensity_report
from .ranking import build_rankings, raw_click_score_rows
from .relevance import (
    build_relevance_report,
    family_document_ids,
    train_family_models,
    unweighted_score_records,
)


DEFAULT_CONFIG = {
    "bucket_edges": [2, 5, 10],
    "confidence": 0.95,
    "min_bucket_samples": 30,
    "ridge_lambda": 50.0,
    "review_min_support": 5,
    "review_high_relevance": 2.0,
    "review_low_score": 0.34,
    "review_high_score": 0.67,
    "review_high_raw_click_rate": 0.50,
}


def _artifact(
    artifacts: dict[str, list[Any]],
    name: str,
    value: Any,
    jsonl: bool = False,
) -> None:
    if jsonl:
        artifacts[name] = list(value)
    else:
        artifacts[name] = [value]


def _write_artifacts(artifacts: dict[str, list[Any]], out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, values in artifacts.items():
        path = out / name
        if name.endswith(".jsonl"):
            write_jsonl(path, values)
        else:
            write_json(path, values[0])


def run_workbench(
    sessions_path: str | Path,
    documents_path: str | Path,
    db_path: str | Path,
    out_dir: str | Path,
    random_exposures_path: str | Path | None = None,
    config: dict[str, Any] | None = None,
    seed: int | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if config:
        cfg.update(config)
    hashes = input_hashes(
        [documents_path, sessions_path, random_exposures_path]
    )
    run_config = {
        "seed": seed,
        "bucket_edges": list(cfg["bucket_edges"]),
        "confidence": cfg["confidence"],
        "min_bucket_samples": cfg["min_bucket_samples"],
        "ridge_lambda": cfg["ridge_lambda"],
        "review": {
            key: cfg[key]
            for key in (
                "review_min_support",
                "review_high_relevance",
                "review_low_score",
                "review_high_score",
                "review_high_raw_click_rate",
            )
        },
    }
    run_id = run_id or deterministic_run_id(hashes, run_config)

    dataset = prepare_dataset(
        sessions_path,
        documents_path,
        random_exposures_path,
    )
    buckets = estimate_propensities(
        dataset,
        bucket_edges=cfg["bucket_edges"],
        confidence=cfg["confidence"],
        min_samples=cfg["min_bucket_samples"],
    )
    propensity = propensity_report(
        buckets,
        dataset,
        cfg["bucket_edges"],
        cfg["confidence"],
        cfg["min_bucket_samples"],
    )

    weighted_models, unweighted_models = train_family_models(
        dataset,
        buckets,
        bucket_edges=cfg["bucket_edges"],
        ridge_lambda=cfg["ridge_lambda"],
    )
    relevance_report, score_records, contribution_records = (
        build_relevance_report(
            dataset,
            buckets,
            weighted_models,
            unweighted_models,
            bucket_edges=cfg["bucket_edges"],
            ridge_lambda=cfg["ridge_lambda"],
        )
    )
    unweighted_rows = unweighted_score_records(dataset, unweighted_models)
    raw_click_rows = raw_click_score_rows(dataset)
    rerank_report, rerank_items = build_rankings(
        dataset,
        score_records,
        unweighted_rows,
        raw_click_rows,
    )
    evaluation = evaluate_strata(
        dataset,
        buckets,
        raw_click_rows,
        unweighted_rows,
        score_records,
    )
    review_queue = build_review_queue(
        dataset,
        score_records,
        min_support=int(cfg["review_min_support"]),
        high_relevance=float(cfg["review_high_relevance"]),
        low_score=float(cfg["review_low_score"]),
        high_score=float(cfg["review_high_score"]),
        high_raw_click_rate=float(cfg["review_high_raw_click_rate"]),
    )

    matched_documents = matched_document_records(dataset)
    query_family_records = []
    for family_id in sorted(dataset.families):
        family = dataset.families[family_id]
        document_ids = family_document_ids(dataset, family_id)
        family_exposures = [
            row for row in dataset.exposures if row.family_id == family_id
        ]
        record = {
            "family_id": family_id,
            "query_raw": family.query_raw,
            "query_normalized": family.query_normalized,
            "source_lang": family.source_lang,
            "target_lang": family.target_lang,
            "grouping_key": "source_lang + target_lang + normalized query",
            "document_ids": document_ids,
            "matched_document_count": len(document_ids),
            "exposure_count": len(family_exposures),
            "random_exposure_count": sum(
                1 for row in family_exposures if row.random_exposure
            ),
            "click_missing_count": sum(
                1 for row in family_exposures if row.click_missing
            ),
        }
        query_family_records.append(record)

    summary = {
        "run_id": run_id,
        "seed": seed,
        "query_family_count": len(dataset.families),
        "document_count": len(
            {row.document_id for row in dataset.exposures}
        ),
        "exposure_count": len(dataset.exposures),
        "random_exposure_count": len(dataset.random_exposures),
        "missing_click_exposure_count": sum(
            1 for row in dataset.exposures if row.click_missing
        ),
        "relevance_score_count": len(score_records),
        "score_contribution_count": len(contribution_records),
        "rerank_item_count": len(rerank_items),
        "review_item_count": review_queue["item_count"],
        "evaluation_readout": evaluation["readout"],
        "config": run_config,
        "database": str(db_path),
    }
    run_meta = {
        "run_id": run_id,
        "seed": seed,
        "input_hashes": hashes,
        "config": run_config,
        "summary": summary,
    }

    artifacts: dict[str, list[Any]] = {}
    summary["output_files"] = [
        "query_families.json",
        "matched_documents.jsonl",
        "propensity.json",
        "relevance_scores.jsonl",
        "score_contributions.jsonl",
        "rerank.json",
        "rerank_changes.jsonl",
        "evaluation.json",
        "review_queue.json",
        "run_summary.json",
    ]
    _artifact(
        artifacts,
        "query_families.json",
        {
            "grouping_rule": "source_lang + target_lang + NFKC-casefold query",
            "families": query_family_records,
        },
    )
    _artifact(
        artifacts,
        "matched_documents.jsonl",
        matched_documents,
        jsonl=True,
    )
    _artifact(artifacts, "propensity.json", propensity)
    _artifact(artifacts, "relevance_scores.jsonl", score_records, jsonl=True)
    _artifact(
        artifacts,
        "score_contributions.jsonl",
        contribution_records,
        jsonl=True,
    )
    _artifact(artifacts, "rerank.json", rerank_report)
    _artifact(
        artifacts,
        "rerank_changes.jsonl",
        rerank_items,
        jsonl=True,
    )
    _artifact(artifacts, "evaluation.json", evaluation)
    _artifact(artifacts, "review_queue.json", review_queue)
    _artifact(artifacts, "run_summary.json", summary)

    _write_artifacts(artifacts, out_dir)
    persist_run(
        db_path,
        run_meta,
        artifacts,
        query_family_records,
        matched_documents,
        propensity["buckets"],
        score_records,
        contribution_records,
        rerank_items,
        evaluation["layers"],
        review_queue["items"],
    )
    return {
        "run_id": run_id,
        "summary": summary,
        "propensity": propensity,
        "evaluation": evaluation,
        "review_queue": review_queue,
        "rerank": rerank_report,
        "score_records": score_records,
        "datasets": dataset,
    }
