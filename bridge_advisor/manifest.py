"""Deterministic JSON manifest and digest helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .cost import CostModel
from .generator import GeneratedDatabase
from .model import QueryAnalysis, QuerySpec
from .schema import SCHEMA


def catalog_payload(catalog: tuple[QuerySpec, ...]) -> dict[str, object]:
    queries: list[dict[str, object]] = []
    for query in catalog:
        candidates: list[dict[str, object]] = []
        for candidate in query.candidates:
            candidates.append(
                {
                    "candidate_id": candidate.candidate_id,
                    "kind": candidate.kind,
                    "description": candidate.description,
                    "sql": candidate.sql,
                    "pushed_conjunct_ids": list(candidate.pushed_conjunct_ids),
                    "projected_columns": {
                        alias: list(columns)
                        for alias, columns in candidate.projected_columns.items()
                    },
                    "pruned_columns": {
                        alias: list(columns)
                        for alias, columns in candidate.pruned_columns.items()
                    },
                }
            )
        queries.append(
            {
                "query_id": query.query_id,
                "name": query.name,
                "sql": query.sql,
                "candidates": candidates,
            }
        )
    return {"queries": queries}


def canonical_digest(payload: object) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def catalog_digest(catalog: tuple[QuerySpec, ...]) -> str:
    return canonical_digest(catalog_payload(catalog))


def build_manifest(
    *,
    generated: GeneratedDatabase,
    catalog: tuple[QuerySpec, ...],
    analyses: tuple[QueryAnalysis, ...],
    model: CostModel,
    data_digest: str,
) -> dict[str, object]:
    return {
        "generator": {
            "seed": generated.seed,
            "database_file": generated.path.name,
            "table_rows": dict(generated.table_rows),
            "data_sha256": data_digest,
            "catalog_sha256": catalog_digest(catalog),
        },
        "schema": {
            "page_size_bytes": model.page_size_bytes,
            "tables": [
                {
                    "name": table.name,
                    "row_width_bytes": table.row_width_bytes,
                    "columns": [
                        {
                            "name": column.name,
                            "width_bytes": column.width_bytes,
                        }
                        for column in table.columns
                    ],
                }
                for table in SCHEMA.tables
            ],
        },
        "cost_model": {
            "link_rtt_ms": str(model.link_rtt_ms),
            "link_bandwidth_bytes_per_ms": str(model.link_bandwidth_bytes_per_ms),
            "replica_backfill_page_ms": str(model.replica_backfill_page_ms),
            "local_read_page_ms": str(model.local_read_page_ms),
            "local_backfill_page_ms": str(model.local_backfill_page_ms),
        },
        "catalog": catalog_payload(catalog),
        "decisions": [
            {
                "query_id": analysis.query_id,
                "decision": analysis.decision,
                "selected_candidate_id": analysis.selected_candidate_id,
                "decision_reason": analysis.decision_reason,
            }
            for analysis in analyses
        ],
    }


def write_manifest(path: str | Path, manifest: dict[str, object]) -> str:
    text = (
        json.dumps(
            manifest,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    )
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return text
