"""Normalize search sessions, metadata judgments, and random-exposure flags."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .io_utils import read_records
from .models import Document, Exposure, PreparedDataset, QueryFamily
from .text import family_key, normalize_query, stable_id


def load_documents(path: str | Path) -> dict[str, Document]:
    documents: dict[str, Document] = {}
    for record in read_records(path):
        document_id = str(record.get("document_id") or record.get("id") or "")
        if not document_id:
            raise ValueError(f"document record without document_id in {path}")
        judgments: dict[str, float] = {}

        raw_judgments = record.get("judgments") or record.get("relevance_judgments") or {}
        if isinstance(raw_judgments, dict):
            for query, relevance in raw_judgments.items():
                judgments[normalize_query(str(query))] = float(relevance)
        elif isinstance(raw_judgments, list):
            for judgment in raw_judgments:
                if not isinstance(judgment, dict):
                    continue
                query = (
                    judgment.get("query_normalized")
                    or judgment.get("normalized_query")
                    or judgment.get("query")
                )
                relevance = judgment.get("relevance", judgment.get("label"))
                if query is not None and relevance is not None:
                    judgments[normalize_query(str(query))] = float(relevance)

        for query_key in ("query", "matched_query", "normalized_query"):
            if query_key in record and "relevance" in record:
                judgments[normalize_query(str(record[query_key]))] = float(
                    record["relevance"]
                )
        documents[document_id] = Document(
            document_id=document_id,
            document=record,
            judgments=judgments,
        )
    return documents


def load_random_exposure_ids(path: str | Path | None) -> set[str] | None:
    if path is None:
        return None
    ids = set()
    for record in _raw_exposure_rows(read_records(path)):
        exposure_id = record.get("exposure_id")
        if exposure_id:
            ids.add(str(exposure_id))
    return ids


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return False


def _raw_exposure_rows(records: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for record in records:
        items = record.get("items") or record.get("results") or record.get("documents")
        if isinstance(items, list) and not record.get("document_id"):
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                merged = dict(item)
                for key in (
                    "session_id",
                    "query",
                    "query_normalized",
                    "source_lang",
                    "target_lang",
                    "family_id",
                    "is_random_exposure",
                    "random_exposure",
                    "exposure_mode",
                    "probe_side",
                    "probe_family_id",
                ):
                    if key in record and key not in merged:
                        merged[key] = record[key]
                merged["_item_index"] = index
                yield merged
        else:
            yield record


def _session_is_random(record: dict[str, Any]) -> bool:
    if "is_random_exposure" in record:
        return _as_bool(record["is_random_exposure"])
    if "random_exposure" in record:
        return _as_bool(record["random_exposure"])
    return str(record.get("exposure_mode", "")).lower().startswith("random")


def _label_from_item(item: dict[str, Any]) -> tuple[float | None, str]:
    for key in ("true_relevance", "relevance_label", "graded_relevance", "relevance"):
        if key in item and item[key] is not None:
            return float(item[key]), "exposure_label"
    return None, "missing"


def _metadata_relevance(
    document: Document | None,
    normalized_query: str,
    family_id: str,
) -> tuple[float | None, str]:
    if document is None:
        return None, "missing_document"
    if normalized_query in document.judgments:
        return document.judgments[normalized_query], "metadata_judgment"
    judgments = document.document.get("judgments")
    if isinstance(judgments, list):
        for judgment in judgments:
            if not isinstance(judgment, dict):
                continue
            if judgment.get("family_id") == family_id:
                relevance = judgment.get("relevance", judgment.get("label"))
                if relevance is not None:
                    return float(relevance), "metadata_judgment"
    return None, "missing"


def prepare_dataset(
    sessions_path: str | Path,
    documents_path: str | Path,
    random_exposures_path: str | Path | None = None,
) -> PreparedDataset:
    documents = load_documents(documents_path)
    random_ids = load_random_exposure_ids(random_exposures_path)
    families: dict[str, QueryFamily] = {}
    exposures: list[Exposure] = []

    for item_index, item in enumerate(
        _raw_exposure_rows(read_records(sessions_path))
    ):
        document_id = (
            item.get("document_id")
            or item.get("doc_id")
            or item.get("document")
            or item.get("id")
        )
        if not document_id:
            raise ValueError("exposure row without document_id")
        document_id = str(document_id)
        document = documents.get(document_id)
        query_raw = str(
            item.get("query")
            or item.get("query_text")
            or item.get("query_raw")
            or ""
        )
        normalized = normalize_query(
            str(
                item.get("query_normalized")
                or item.get("normalized_query")
                or query_raw
            )
        )
        source_lang = str(
            item.get("source_lang")
            or item.get("query_lang")
            or (document.document.get("source_lang") if document else "")
            or ""
        ).lower()
        target_lang = str(
            item.get("target_lang")
            or item.get("result_lang")
            or (document.document.get("target_lang") if document else "")
            or ""
        ).lower()
        if not source_lang or not target_lang:
            raise ValueError(
                f"exposure {item.get('exposure_id', item_index)} lacks language pair"
            )
        if not normalized:
            raise ValueError(
                f"exposure {item.get('exposure_id', item_index)} lacks a query"
            )

        fid = family_key(source_lang, target_lang, normalized)
        if fid not in families:
            families[fid] = QueryFamily(
                family_id=fid,
                query_raw=query_raw,
                query_normalized=normalized,
                source_lang=source_lang,
                target_lang=target_lang,
            )

        session_id = str(
            item.get("session_id")
            or item.get("search_session_id")
            or stable_id(fid, document_id, item.get("position"), prefix="session")
        )
        position_value = item.get("position", item.get("rank"))
        if position_value is None:
            position = int(item.get("_item_index", 0)) + 1
        else:
            position = int(position_value)
        if position <= 0:
            raise ValueError(f"exposure {item.get('exposure_id')} has invalid position")

        exposure_id = str(
            item.get("exposure_id")
            or stable_id(session_id, document_id, position, prefix="exp")
        )
        click_missing = "clicked" not in item or item.get("clicked") is None
        clicked = None if click_missing else _as_bool(item.get("clicked"))
        skip_missing = "skipped" not in item or item.get("skipped") is None
        skipped = (
            None
            if "skipped" not in item or item.get("skipped") is None
            else _as_bool(item.get("skipped"))
        )
        if random_ids is not None:
            random_exposure = exposure_id in random_ids
        else:
            random_exposure = _session_is_random(item)

        true_relevance, relevance_source = _label_from_item(item)
        if true_relevance is None:
            true_relevance, relevance_source = _metadata_relevance(
                document, normalized, fid
            )
        true_propensity = item.get(
            "true_position_propensity",
            item.get("true_propensity"),
        )

        exposures.append(
            Exposure(
                exposure_id=exposure_id,
                session_id=session_id,
                family_id=fid,
                query_raw=query_raw,
                query_normalized=normalized,
                source_lang=source_lang,
                target_lang=target_lang,
                document_id=document_id,
                position=position,
                clicked=clicked,
                skipped=skipped,
                click_missing=click_missing,
                skip_missing=skip_missing,
                random_exposure=random_exposure,
                true_relevance=true_relevance,
                relevance_source=relevance_source,
                true_propensity=(
                    float(true_propensity) if true_propensity is not None else None
                ),
                raw_record=dict(item),
            )
        )

    exposures.sort(
        key=lambda record: (
            record.family_id,
            record.session_id,
            record.position,
            record.exposure_id,
        )
    )
    return PreparedDataset(
        families=families,
        documents=documents,
        exposures=exposures,
    )


def matched_document_records(dataset: PreparedDataset) -> list[dict[str, Any]]:
    """Return one joined record per exposure, retaining audit fields."""

    records = []
    for exposure in dataset.exposures:
        document = dataset.documents.get(exposure.document_id)
        metadata = document.document if document else {}
        record = exposure.as_record()
        record.update(
            {
                "matched_document": True,
                "title": metadata.get("title"),
                "original_title": metadata.get("original_title"),
                "translation_title": metadata.get("translation_title"),
                "kind": metadata.get("kind"),
                "is_translation": metadata.get("is_translation"),
                "match_basis": "session exposure joined to metadata by document_id",
            }
        )
        if exposure.click_missing:
            record["click_status"] = "missing_click_field"
        elif exposure.clicked:
            record["click_status"] = "clicked"
        else:
            record["click_status"] = "not_clicked"
        records.append(record)
    return records
