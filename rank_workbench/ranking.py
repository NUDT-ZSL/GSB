"""Per-family reranking and rank-change explanations."""

from __future__ import annotations

from typing import Any

from .models import PreparedDataset
from .relevance import family_document_ids


def _truth_for(dataset: PreparedDataset, family_id: str, document_id: str) -> float:
    for row in dataset.exposures:
        if (
            row.family_id == family_id
            and row.document_id == document_id
            and row.true_relevance is not None
        ):
            return row.true_relevance
    return 0.0


def _title_for(dataset: PreparedDataset, document_id: str) -> str:
    document = dataset.documents.get(document_id)
    return str(document.document.get("title") or "") if document else ""


def raw_click_score_rows(dataset: PreparedDataset) -> list[dict[str, Any]]:
    rows = []
    for family_id in sorted(dataset.families):
        for document_id in family_document_ids(dataset, family_id):
            exposures = [
                row
                for row in dataset.exposures
                if row.family_id == family_id and row.document_id == document_id
            ]
            known = [row for row in exposures if not row.click_missing]
            clicks = sum(1 for row in known if row.clicked)
            records = len(known)
            rows.append(
                {
                    "family_id": family_id,
                    "document_id": document_id,
                    "clicks": clicks,
                    "known_click_observations": records,
                    "click_rate": clicks / records if records else 0.0,
                    "all_exposures": len(exposures),
                    "missing_click_observations": len(exposures) - len(known),
                    "score": float(clicks),
                    "source": "raw click count from all exposures",
                }
            )
    return rows


def oracle_score_rows(dataset: PreparedDataset) -> list[dict[str, Any]]:
    rows = []
    for family_id in sorted(dataset.families):
        for document_id in family_document_ids(dataset, family_id):
            relevance = _truth_for(dataset, family_id, document_id)
            rows.append(
                {
                    "family_id": family_id,
                    "document_id": document_id,
                    "score": relevance,
                    "true_relevance": relevance,
                    "source": "ground-truth relevance annotation",
                }
            )
    return rows


def _rank_rows(
    families: dict[str, Any],
    score_rows: list[dict[str, Any]],
    score_key: str = "score",
) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in score_rows:
        grouped.setdefault(row["family_id"], []).append(row)
    ranked: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for family_id in families:
        rows = grouped.get(family_id, [])
        ordered = sorted(
            rows,
            key=lambda row: (
                -float(row.get(score_key, 0.0)),
                row["document_id"],
            ),
        )
        ranked[family_id] = [(row["document_id"], row) for row in ordered]
    return ranked


def build_rankings(
    dataset: PreparedDataset,
    weighted_score_rows: list[dict[str, Any]],
    unweighted_score_rows: list[dict[str, Any]],
    raw_click_rows: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if raw_click_rows is None:
        raw_click_rows = raw_click_score_rows(dataset)
    oracle_rows = oracle_score_rows(dataset)

    weighted = _rank_rows(dataset.families, weighted_score_rows)
    unweighted = _rank_rows(dataset.families, unweighted_score_rows)
    raw_click = _rank_rows(dataset.families, raw_click_rows, score_key="clicks")
    oracle = _rank_rows(dataset.families, oracle_rows)

    unweighted_scores = {
        (row["family_id"], row["document_id"]): row for row in unweighted_score_rows
    }
    raw_click_scores = {
        (row["family_id"], row["document_id"]): row for row in raw_click_rows
    }

    changes = []
    detail = []
    for family_id in sorted(dataset.families):
        old_ranks = {
            document_id: rank
            for rank, (document_id, _) in enumerate(raw_click[family_id], start=1)
        }
        new_order = [document_id for document_id, _ in weighted[family_id]]
        family_change = {
            "family_id": family_id,
            "query_normalized": dataset.families[family_id].query_normalized,
            "source_lang": dataset.families[family_id].source_lang,
            "target_lang": dataset.families[family_id].target_lang,
            "items": [],
        }
        for new_rank, (document_id, score_row) in enumerate(
            weighted[family_id], start=1
        ):
            old_rank = old_ranks[document_id]
            delta = new_rank - old_rank
            direction = "up" if delta < 0 else "down" if delta > 0 else "unchanged"
            item = {
                "family_id": family_id,
                "document_id": document_id,
                "title": _title_for(dataset, document_id),
                "old_rank": old_rank,
                "new_rank": new_rank,
                "rank_delta": delta,
                "direction": direction,
                "old_score_source": "raw click count",
                "old_score": raw_click_scores[(family_id, document_id)]["clicks"],
                "new_score": score_row["score"],
                "unweighted_ablation_score": unweighted_scores[
                    (family_id, document_id)
                ]["score"],
                "true_relevance": score_row.get("true_relevance"),
                "primary_weighted_sample": score_row.get("primary_driver"),
                "supporting_sample_count": len(
                    score_row.get("supporting_exposure_ids", [])
                ),
                "position_buckets": score_row.get("position_buckets", []),
            }
            family_change["items"].append(item)
            changes.append(item)
        family_change["old_click_order"] = [
            document_id for document_id, _ in raw_click[family_id]
        ]
        family_change["new_relevance_order"] = new_order
        family_change["unweighted_order"] = [
            document_id for document_id, _ in unweighted[family_id]
        ]
        family_change["oracle_order"] = [
            document_id for document_id, _ in oracle[family_id]
        ]
        detail.append(family_change)

    report = {
        "method": "descending IPS-weighted relevance score, document_id as final tie-break",
        "families": detail,
        "changes": changes,
        "ranking_sets": {
            "raw_click": {
                family_id: [document_id for document_id, _ in rows]
                for family_id, rows in raw_click.items()
            },
            "unweighted_ablation": {
                family_id: [document_id for document_id, _ in rows]
                for family_id, rows in unweighted.items()
            },
            "reranked": {
                family_id: [document_id for document_id, _ in rows]
                for family_id, rows in weighted.items()
            },
            "oracle": {
                family_id: [document_id for document_id, _ in rows]
                for family_id, rows in oracle.items()
            },
        },
    }
    return report, changes
