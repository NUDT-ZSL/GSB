"""End-to-end work-order processing and deterministic result persistence."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .constants import (
    DEFAULT_APPEARANCE_MIN_SCORE,
    DEFAULT_MIN_RECOMMENDATIONS,
    DEFAULT_TEXT_MIN_SCORE,
    SCHEMA_VERSION,
)
from .data import snapshot_fingerprint
from .diagnostics import diagnose_coverage
from .errors import BusinessError, QueryError
from .query import QueryConditions, parse_query
from .ranking import rank_candidates
from .recall import (
    adaptive_recall_limit,
    appearance_recall,
    merge_recalls,
    text_recall,
)
from .validation import validate_candidate


def _snapshot_metadata(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": snapshot["snapshot_version"],
        "fingerprint": snapshot_fingerprint(snapshot),
        "relation_count": len(snapshot["relations"]),
    }


def _description(work_order: dict[str, Any]) -> str:
    description = work_order.get("description", work_order.get("text", ""))
    return description if isinstance(description, str) else str(description)


def _version_constraint(work_order: dict[str, Any]) -> Any:
    for field in ("version_constraint", "version_range", "version"):
        if field in work_order:
            return work_order[field]
    return None


def _query_appearance(work_order: dict[str, Any]) -> dict[str, Any] | None:
    for field in (
        "query_appearance",
        "appearance",
        "query_photo",
        "photo_signature",
    ):
        value = work_order.get(field)
        if value is not None:
            if not isinstance(value, dict):
                raise QueryError(
                    "查询外观签名必须是对象",
                    missing=["query_appearance"],
                    details={"field": field, "type": type(value).__name__},
                )
            if "color_histogram" not in value and "histogram" in value:
                value = {
                    **value,
                    "color_histogram": value["histogram"],
                }
            if "shape_signature" not in value and "shape" in value:
                value = {
                    **value,
                    "shape_signature": value["shape"],
                }
            return value
    return None


def _accessory_index(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        accessory["accessory_id"]: accessory
        for accessory in catalog["accessories"]
    }


def _build_candidate(
    merged: dict[str, Any],
    accessory: dict[str, Any],
    conditions: QueryConditions,
    catalog: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    category_info = catalog["categories"][accessory["category_code"]]
    validation = validate_candidate(conditions, accessory, snapshot)
    recalled_by = "both" if merged["dual_route"] else (
        "appearance" if merged["appearance_rank"] is not None else "text"
    )
    return {
        "accessory_id": accessory["accessory_id"],
        "name": accessory["name"],
        "catalog_model_codes": list(accessory["model_codes"]),
        "catalog_category_code": accessory["category_code"],
        "catalog_category_name": category_info["name"],
        "catalog_keywords": list(accessory["keywords"]),
        "recall": {
            "appearance_score": merged["appearance_score"],
            "appearance_rank": merged["appearance_rank"],
            "text_score": merged["text_score"],
            "text_rank": merged["text_rank"],
            "dual_route": merged["dual_route"],
            "recalled_by": recalled_by,
            "rank_contributions": dict(merged["rank_contributions"]),
            "combined_rank_contribution": merged["combined_rank_contribution"],
            "merge_order": merged["merge_order"],
        },
        "validation": validation,
    }


def process_work_order(
    work_order: dict[str, Any],
    catalog: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    limit: int | None = None,
    appearance_min_score: float = DEFAULT_APPEARANCE_MIN_SCORE,
    text_min_score: float = DEFAULT_TEXT_MIN_SCORE,
    min_recommendations: int = DEFAULT_MIN_RECOMMENDATIONS,
) -> dict[str, Any]:
    """Process one order, returning machine-readable errors instead of raising."""

    order_id = str(work_order.get("order_id", "UNKNOWN"))
    description = _description(work_order)
    snapshot_metadata = _snapshot_metadata(snapshot)
    try:
        conditions = parse_query(
            description,
            version_constraint=_version_constraint(work_order),
        )
        query_appearance = _query_appearance(work_order)
        effective_limit = (
            adaptive_recall_limit(len(catalog["accessories"]))
            if limit is None
            else max(0, int(limit))
        )
        appearance_results = appearance_recall(
            query_appearance,
            catalog,
            limit=effective_limit,
            min_score=appearance_min_score,
        )
        text_results = text_recall(
            conditions,
            catalog,
            limit=effective_limit,
            min_score=text_min_score,
        )
        merged_results = merge_recalls(appearance_results, text_results)
        accessories = _accessory_index(catalog)
        candidates = [
            _build_candidate(
                merged,
                accessories[merged["accessory_id"]],
                conditions,
                catalog,
                snapshot,
            )
            for merged in merged_results
        ]
        ranked_candidates = rank_candidates(candidates)
        coverage = diagnose_coverage(
            appearance_results,
            text_results,
            ranked_candidates,
            min_recommendations=min_recommendations,
        )
        return {
            "ok": True,
            "result_schema_version": SCHEMA_VERSION,
            "order_id": order_id,
            "description": description,
            "query": conditions.to_dict(),
            "snapshot_version": snapshot["snapshot_version"],
            "snapshot": snapshot_metadata,
            "recall_limit": effective_limit,
            "thresholds": {
                "appearance_min_score": appearance_min_score,
                "text_min_score": text_min_score,
                "min_recommendations": min_recommendations,
            },
            "recall": {
                "appearance": appearance_results,
                "text": text_results,
                "merged": merged_results,
            },
            "candidates": ranked_candidates,
            "coverage": coverage,
        }
    except QueryError as exc:
        error = exc.to_dict()
        error.update(
            {
                "order_id": order_id,
                "description": description,
                "snapshot_version": snapshot["snapshot_version"],
                "snapshot": snapshot_metadata,
            }
        )
        return error
    except BusinessError as exc:
        error = exc.to_dict()
        error.update(
            {
                "order_id": order_id,
                "description": description,
                "snapshot_version": snapshot["snapshot_version"],
                "snapshot": snapshot_metadata,
            }
        )
        return error


def process_batch(
    work_orders: list[dict[str, Any]],
    catalog: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    limit: int | None = None,
    appearance_min_score: float = DEFAULT_APPEARANCE_MIN_SCORE,
    text_min_score: float = DEFAULT_TEXT_MIN_SCORE,
    min_recommendations: int = DEFAULT_MIN_RECOMMENDATIONS,
) -> list[dict[str, Any]]:
    return [
        process_work_order(
            order,
            catalog,
            snapshot,
            limit=limit,
            appearance_min_score=appearance_min_score,
            text_min_score=text_min_score,
            min_recommendations=min_recommendations,
        )
        for order in work_orders
    ]


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_canonical_json(payload), encoding="utf-8")


def _safe_filename(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return safe or "order"


def save_batch_results(
    results: list[dict[str, Any]],
    output_dir: str | Path,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Persist all orders plus the exact snapshot used for later review."""

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    used_ids: set[str] = set()
    for result in results:
        base_name = _safe_filename(str(result["order_id"]))
        file_name = base_name
        suffix = 2
        while file_name in used_ids:
            file_name = f"{base_name}_{suffix}"
            suffix += 1
        used_ids.add(file_name)
        _write_json(directory / f"{file_name}.json", result)

    snapshot_copy = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_version": snapshot["snapshot_version"],
        "fingerprint": snapshot_fingerprint(snapshot),
        "relations": snapshot["relations"],
    }
    _write_json(directory / "snapshot_used.json", snapshot_copy)
    summary = {
        "order_count": len(results),
        "ok_count": sum(1 for item in results if item.get("ok")),
        "error_count": sum(1 for item in results if not item.get("ok")),
        "error_codes": sorted(
            {
                item["error"]["code"]
                for item in results
                if not item.get("ok") and "error" in item
            }
        ),
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "snapshot": {
            "version": snapshot["snapshot_version"],
            "fingerprint": snapshot_fingerprint(snapshot),
            "relation_count": len(snapshot["relations"]),
        },
        "summary": summary,
        "orders": results,
    }
    _write_json(directory / "batch.json", manifest)
    return {
        "ok": True,
        "output_dir": str(directory),
        "snapshot_version": snapshot["snapshot_version"],
        "summary": summary,
    }


def load_saved_result(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    with source.open("r", encoding="utf-8") as handle:
        return json.load(handle)
