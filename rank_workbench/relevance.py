"""Inverse-propensity-weighted document relevance scoring."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .models import Document, Exposure, PreparedDataset, QueryFamily
from .propensity import PositionBucket, weight_for_exposure
from .text import overlap_ratio, tokenize


CONTENT_FEATURES = (
    "source_title_overlap",
    "translation_title_overlap",
    "topic_overlap",
    "is_translation",
    "title_length",
    "has_original_title",
    "has_translation_title",
)


@dataclass
class FamilyModel:
    family_id: str
    feature_names: list[str]
    coefficients: np.ndarray
    document_rows: dict[str, np.ndarray]
    training_samples: int
    ridge_lambda: float
    target: str
    sample_policy: str

    def predict(self, document_id: str) -> float:
        vector = self.document_rows.get(document_id)
        if vector is None:
            return 0.0
        return float(vector @ self.coefficients)

    def components(self, document_id: str) -> dict[str, float]:
        vector = self.document_rows.get(document_id)
        if vector is None:
            return {"document_identity": 0.0, "content": 0.0}
        doc_width = len(self.document_rows)
        identity = float(vector[:doc_width] @ self.coefficients[:doc_width])
        content = float(vector[doc_width:] @ self.coefficients[doc_width:])
        return {"document_identity": identity, "content": content}


def _document_content_vector(
    family: QueryFamily,
    document: Document | None,
) -> tuple[np.ndarray, dict[str, float]]:
    if document is None:
        values = np.zeros(len(CONTENT_FEATURES), dtype=float)
        return values, {name: 0.0 for name in CONTENT_FEATURES}
    metadata = document.document
    query_tokens = tokenize(family.query_raw)
    source_text = " ".join(
        str(metadata.get(key) or "")
        for key in ("original_title", "title", "source_title")
    )
    translation_text = " ".join(
        str(metadata.get(key) or "")
        for key in ("translation_title", "title")
    )
    topics_text = " ".join(str(topic) for topic in metadata.get("topics", []))
    feature_values = {
        "source_title_overlap": overlap_ratio(query_tokens, source_text),
        "translation_title_overlap": overlap_ratio(query_tokens, translation_text),
        "topic_overlap": overlap_ratio(query_tokens, topics_text),
        "is_translation": 1.0 if metadata.get("is_translation") else 0.0,
        "title_length": min(
            1.0, len(str(metadata.get("title") or "")) / max(1.0, len(family.query_raw) * 4)
        ),
        "has_original_title": 1.0 if metadata.get("original_title") else 0.0,
        "has_translation_title": 1.0 if metadata.get("translation_title") else 0.0,
    }
    return (
        np.array([feature_values[name] for name in CONTENT_FEATURES], dtype=float),
        feature_values,
    )


def family_document_ids(
    dataset: PreparedDataset,
    family_id: str,
) -> list[str]:
    return sorted(
        {
            row.document_id
            for row in dataset.exposures
            if row.family_id == family_id
        }
    )


def _fit_family_model(
    dataset: PreparedDataset,
    family: QueryFamily,
    document_ids: list[str],
    rows: list[Exposure],
    target_values: np.ndarray,
    weights: np.ndarray | None,
    ridge_lambda: float,
    target_name: str,
    sample_policy: str,
) -> FamilyModel:
    doc_width = len(document_ids)
    feature_names = [f"doc_identity={document_id}" for document_id in document_ids]
    feature_names.extend(CONTENT_FEATURES)
    document_rows: dict[str, np.ndarray] = {}
    for index, document_id in enumerate(document_ids):
        identity = np.zeros(doc_width, dtype=float)
        identity[index] = 1.0
        content, _ = _document_content_vector(
            family, dataset.documents.get(document_id)
        )
        document_rows[document_id] = np.concatenate([identity, content])
    coefficients = np.zeros(doc_width + len(CONTENT_FEATURES), dtype=float)
    if rows:
        design = np.vstack([document_rows[row.document_id] for row in rows])
        if weights is None:
            design_w = design
            target_w = target_values
        else:
            design_w = design * weights[:, None]
            target_w = target_values * weights
        normal = design_w.T @ design + ridge_lambda * np.eye(design.shape[1])
        right = design_w.T @ target_w
        try:
            coefficients = np.linalg.solve(normal, right)
        except np.linalg.LinAlgError:
            coefficients = np.linalg.lstsq(normal, right, rcond=None)[0]
    return FamilyModel(
        family_id=family.family_id,
        feature_names=feature_names,
        coefficients=coefficients,
        document_rows=document_rows,
        training_samples=len(rows),
        ridge_lambda=ridge_lambda,
        target=target_name,
        sample_policy=sample_policy,
    )


def _training_arrays(
    dataset: PreparedDataset,
    family_id: str,
    buckets: list[PositionBucket],
    bucket_edges: Iterable[int],
    random_only: bool,
    inverse_propensity_target: bool,
) -> tuple[list[Exposure], np.ndarray, np.ndarray | None, list[dict[str, Any]]]:
    rows: list[Exposure] = []
    targets: list[float] = []
    weights: list[float] = []
    provenance: list[dict[str, Any]] = []
    for exposure in dataset.exposures:
        if exposure.family_id != family_id or exposure.click_missing:
            continue
        if random_only and not exposure.random_exposure:
            continue
        clicked = 1.0 if exposure.clicked else 0.0
        if inverse_propensity_target:
            weight_info = weight_for_exposure(exposure, buckets, bucket_edges)
            if weight_info is None:
                continue
            weight = float(weight_info["weight"])
            target = clicked * weight
            weights.append(1.0)
            provenance.append(
                {
                    "exposure_id": exposure.exposure_id,
                    "session_id": exposure.session_id,
                    "document_id": exposure.document_id,
                    "position": exposure.position,
                    "clicked": bool(clicked),
                    "position_bucket": weight_info["position_bucket"],
                    "propensity": weight_info["propensity"],
                    "weight": weight,
                    "weight_source": weight_info["weight_source"],
                    "inverse_propensity_outcome": target,
                    "bucket_stability": weight_info["bucket_stability"],
                }
            )
        else:
            target = clicked
            weights.append(1.0)
        rows.append(exposure)
        targets.append(target)
    return (
        rows,
        np.asarray(targets, dtype=float),
        np.asarray(weights, dtype=float) if weights else None,
        provenance,
    )


def train_family_models(
    dataset: PreparedDataset,
    buckets: list[PositionBucket],
    bucket_edges: Iterable[int] = (2, 5, 10),
    ridge_lambda: float = 50.0,
) -> tuple[dict[str, FamilyModel], dict[str, FamilyModel]]:
    """Train IPS models plus an unweighted ablation for attribution."""

    weighted_models: dict[str, FamilyModel] = {}
    unweighted_models: dict[str, FamilyModel] = {}
    for family_id in sorted(dataset.families):
        family = dataset.families[family_id]
        document_ids = family_document_ids(dataset, family_id)

        rows, targets, _, _ = _training_arrays(
            dataset,
            family_id,
            buckets,
            bucket_edges,
            random_only=True,
            inverse_propensity_target=True,
        )
        weighted_models[family_id] = _fit_family_model(
            dataset,
            family,
            document_ids,
            rows,
            targets,
            None,
            ridge_lambda,
            "clicked / propensity (IPS pseudo-outcome)",
            "known click outcomes from randomized exposures only",
        )

        rows, targets, _, _ = _training_arrays(
            dataset,
            family_id,
            buckets,
            bucket_edges,
            random_only=False,
            inverse_propensity_target=False,
        )
        unweighted_models[family_id] = _fit_family_model(
            dataset,
            family,
            document_ids,
            rows,
            targets,
            None,
            ridge_lambda,
            "clicked (unweighted ablation)",
            "known click outcomes from all exposures",
        )
    return weighted_models, unweighted_models


def _driver(
    provenance: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not provenance:
        return None
    clicked = [row for row in provenance if row["clicked"]]
    candidates = clicked or provenance
    return max(
        candidates,
        key=lambda row: (
            float(row["inverse_propensity_outcome"]),
            float(row["weight"]),
            row["exposure_id"],
        ),
    )


def build_relevance_report(
    dataset: PreparedDataset,
    buckets: list[PositionBucket],
    weighted_models: dict[str, FamilyModel],
    unweighted_models: dict[str, FamilyModel],
    bucket_edges: Iterable[int] = (2, 5, 10),
    ridge_lambda: float = 50.0,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build document scores and per-exposure weight provenance."""

    score_records: list[dict[str, Any]] = []
    contribution_records: list[dict[str, Any]] = []
    family_model_records = []

    for family_id in sorted(dataset.families):
        family = dataset.families[family_id]
        model = weighted_models[family_id]
        document_ids = family_document_ids(dataset, family_id)
        raw_predictions = {
            document_id: model.predict(document_id)
            for document_id in document_ids
        }
        prediction_min = min(raw_predictions.values(), default=0.0)
        prediction_max = max(raw_predictions.values(), default=0.0)
        prediction_span = prediction_max - prediction_min
        family_model_records.append(
            {
                "family_id": family_id,
                "query_normalized": family.query_normalized,
                "source_lang": family.source_lang,
                "target_lang": family.target_lang,
                "feature_names": model.feature_names,
                "coefficients": {
                    name: float(value)
                    for name, value in zip(model.feature_names, model.coefficients)
                },
                "training_samples": model.training_samples,
                "ridge_lambda": model.ridge_lambda,
                "target": model.target,
                "sample_policy": model.sample_policy,
            }
        )
        for document_id in document_ids:
            rows, _, _, provenance = _training_arrays(
                dataset,
                family_id,
                buckets,
                bucket_edges,
                random_only=True,
                inverse_propensity_target=True,
            )
            document_rows = [
                row for row in provenance if row["document_id"] == document_id
            ]
            weighted_clicks = sum(
                float(row["inverse_propensity_outcome"]) for row in document_rows
            )
            weight_sum = sum(float(row["weight"]) for row in document_rows)
            ips_click_rate = weighted_clicks / len(document_rows) if document_rows else 0.0
            raw_clicks = sum(1 for row in document_rows if row["clicked"])
            raw_click_rate = raw_clicks / len(document_rows) if document_rows else 0.0
            raw_score = raw_predictions[document_id]
            score = (
                (raw_score - prediction_min) / prediction_span
                if prediction_span > 1e-12
                else min(1.0, max(0.0, raw_score))
            )
            model_components = model.components(document_id)
            exposure_rows = [
                row
                for row in dataset.exposures
                if row.family_id == family_id and row.document_id == document_id
            ]
            missing_clicks = sum(1 for row in exposure_rows if row.click_missing)
            bucket_ids = sorted({row["position_bucket"] for row in document_rows})
            driver = _driver(document_rows)
            score_record = {
                "family_id": family_id,
                "query_normalized": family.query_normalized,
                "source_lang": family.source_lang,
                "target_lang": family.target_lang,
                "document_id": document_id,
                "score": score,
                "score_raw": raw_score,
                "score_normalization": {
                    "method": "family min-max calibration",
                    "family_min_raw_score": prediction_min,
                    "family_max_raw_score": prediction_max,
                },
                "ips_click_rate": ips_click_rate,
                "raw_click_rate": raw_click_rate,
                "raw_clicks": raw_clicks,
                "known_click_observations": len(document_rows),
                "missing_click_observations": missing_clicks,
                "all_exposures": len(exposure_rows),
                "weighted_click_sum": weighted_clicks,
                "weight_sum": weight_sum,
                "mean_weight": weight_sum / len(document_rows) if document_rows else 0.0,
                "position_buckets": bucket_ids,
                "weight_sources": sorted(
                    {
                        (
                            row["position_bucket"],
                            row["weight_source"],
                        )
                        for row in document_rows
                    }
                ),
                "supporting_exposure_ids": sorted(
                    row["exposure_id"] for row in document_rows
                ),
                "model_components": model_components,
                "true_relevance": _document_truth(dataset, family_id, document_id),
                "relevance_source": _document_relevance_source(
                    dataset, family_id, document_id
                ),
                "primary_driver": driver,
            }
            score_records.append(score_record)
            for row in document_rows:
                record = {
                    "family_id": family_id,
                    "document_id": document_id,
                    "exposure_id": row["exposure_id"],
                    "session_id": row["session_id"],
                    "position": row["position"],
                    "clicked": row["clicked"],
                    "position_bucket": row["position_bucket"],
                    "propensity": row["propensity"],
                    "weight": row["weight"],
                    "weight_source": row["weight_source"],
                    "inverse_propensity_outcome": row["inverse_propensity_outcome"],
                    "bucket_stability": row["bucket_stability"],
                    "model_score": score,
                }
                contribution_records.append(record)

    report = {
        "model": "per-query-family ridge regression on document identity and metadata",
        "assumption": "clicked ~ relevance * position propensity",
        "weighting": "pseudo-outcome clicked / propensity; propensity estimated only from randomized exposures",
        "training_source": "known click outcomes in the random exposure subset",
        "ridge_lambda": ridge_lambda,
        "families": family_model_records,
        "scores": score_records,
    }
    contribution_records.sort(
        key=lambda row: (
            row["family_id"],
            row["document_id"],
            -float(row["weight"]),
            row["exposure_id"],
        )
    )
    return report, score_records, contribution_records


def _document_true_values(
    dataset: PreparedDataset,
    family_id: str,
    document_id: str,
) -> list[float]:
    return [
        row.true_relevance
        for row in dataset.exposures
        if row.family_id == family_id
        and row.document_id == document_id
        and row.true_relevance is not None
    ]


def _document_truth(
    dataset: PreparedDataset,
    family_id: str,
    document_id: str,
) -> float | None:
    values = _document_true_values(dataset, family_id, document_id)
    return values[0] if values else None


def _document_relevance_source(
    dataset: PreparedDataset,
    family_id: str,
    document_id: str,
) -> str:
    for row in dataset.exposures:
        if row.family_id == family_id and row.document_id == document_id:
            return row.relevance_source
    return "missing"


def unweighted_score_records(
    dataset: PreparedDataset,
    models: dict[str, FamilyModel],
) -> list[dict[str, Any]]:
    records = []
    for family_id in sorted(models):
        raw_predictions = {
            document_id: models[family_id].predict(document_id)
            for document_id in family_document_ids(dataset, family_id)
        }
        prediction_min = min(raw_predictions.values(), default=0.0)
        prediction_max = max(raw_predictions.values(), default=0.0)
        prediction_span = prediction_max - prediction_min
        for document_id in family_document_ids(dataset, family_id):
            raw_score = raw_predictions[document_id]
            score = (
                (raw_score - prediction_min) / prediction_span
                if prediction_span > 1e-12
                else min(1.0, max(0.0, raw_score))
            )
            records.append(
                {
                    "family_id": family_id,
                    "document_id": document_id,
                    "score": score,
                    "score_raw": raw_score,
                    "source": "unweighted click ablation",
                }
            )
    return records
