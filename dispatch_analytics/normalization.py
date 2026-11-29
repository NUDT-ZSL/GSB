from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any

_NON_ALNUM = re.compile(r"[^0-9A-Z]")


def normalize_center_code(raw: Any) -> str:
    """Normalize a center code to uppercase ASCII letters/digits only."""
    if raw is None:
        return ""
    value = unicodedata.normalize("NFKC", str(raw)).strip().upper()
    return _NON_ALNUM.sub("", value)


def split_aliases(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[|;,]", value or "") if part.strip()]


def build_center_registry(centers: list[dict[str, str]]) -> dict[str, Any]:
    aliases: dict[str, set[str]] = defaultdict(set)
    centers_by_code: dict[str, dict[str, Any]] = {}
    alias_rows: list[dict[str, Any]] = []
    for row in centers:
        canonical = normalize_center_code(row.get("center_code", ""))
        if not canonical:
            continue
        enriched = {
            "center_code": canonical,
            "center_name": row.get("center_name", ""),
            "region": row.get("region", ""),
            "active": str(row.get("active", "true")).lower() == "true",
        }
        centers_by_code[canonical] = enriched
        raw_aliases = [row.get("center_code", "")] + split_aliases(row.get("aliases", ""))
        for alias in raw_aliases:
            normalized_alias = normalize_center_code(alias)
            if not normalized_alias:
                continue
            aliases[normalized_alias].add(canonical)
            alias_rows.append(
                {
                    "raw_code": alias,
                    "normalized_code": normalized_alias,
                    "canonical_code": canonical,
                    "center_name": enriched["center_name"],
                    "region": enriched["region"],
                    "mapping_status": "registered_alias",
                }
            )

    ambiguous = {key: sorted(values) for key, values in aliases.items() if len(values) > 1}
    return {
        "rule": "NFKC -> trim -> uppercase -> remove all non [0-9A-Z]",
        "aliases": {key: sorted(values) for key, values in aliases.items()},
        "ambiguous": ambiguous,
        "centers_by_code": centers_by_code,
        "alias_rows": alias_rows,
    }


def resolve_center_code(raw: Any, registry: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_center_code(raw)
    if not normalized:
        return {
            "raw_code": "" if raw is None else str(raw),
            "normalized_code": "",
            "canonical_code": "",
            "status": "unmappable",
            "reason": "missing_center_code",
            "region": "",
            "center_name": "",
        }
    candidates = registry["aliases"].get(normalized, [])
    if not candidates:
        return {
            "raw_code": str(raw),
            "normalized_code": normalized,
            "canonical_code": "",
            "status": "unmappable",
            "reason": "unknown_center_code",
            "region": "",
            "center_name": "",
        }
    if len(candidates) > 1:
        return {
            "raw_code": str(raw),
            "normalized_code": normalized,
            "canonical_code": "",
            "status": "unmappable",
            "reason": "ambiguous_center_code:" + "|".join(candidates),
            "region": "",
            "center_name": "",
        }
    canonical = candidates[0]
    center = registry["centers_by_code"].get(canonical, {})
    mapped = str(raw).strip() != canonical or normalized != str(raw).strip()
    return {
        "raw_code": str(raw),
        "normalized_code": normalized,
        "canonical_code": canonical,
        "status": "normalized" if mapped else "canonical",
        "reason": "alias_normalized" if mapped else "already_canonical",
        "region": center.get("region", ""),
        "center_name": center.get("center_name", ""),
    }


def enrich_records(
    rows: list[dict[str, str]],
    registry: dict[str, Any],
    source_table: str,
    ref_builder,
    center_field: str = "center_code",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return resolvable rows, normalization-map rows, and unmappable rows."""
    resolved_rows: list[dict[str, Any]] = []
    map_rows: list[dict[str, Any]] = []
    unmappable_rows: list[dict[str, Any]] = []
    for row in rows:
        resolved = resolve_center_code(row.get(center_field, ""), registry)
        reference = ref_builder(row)
        map_rows.append(
            {
                "source_table": source_table,
                "record_ref": reference,
                "raw_code": resolved["raw_code"],
                "normalized_code": resolved["normalized_code"],
                "canonical_code": resolved["canonical_code"],
                "mapping_status": resolved["status"],
                "reason": resolved["reason"],
            }
        )
        if resolved["status"] == "unmappable":
            unmappable_rows.append(
                {
                    "source_table": source_table,
                    "record_ref": reference,
                    "raw_code": resolved["raw_code"],
                    "normalized_code": resolved["normalized_code"],
                    "reason": resolved["reason"],
                }
            )
            continue
        enriched = dict(row)
        enriched["center_code"] = resolved["canonical_code"]
        enriched["_center_raw"] = resolved["raw_code"]
        enriched["_center_normalized"] = resolved["normalized_code"]
        enriched["_center_was_normalized"] = (
            resolved["canonical_code"] != resolved["raw_code"]
        )
        resolved_rows.append(enriched)
    return resolved_rows, map_rows, unmappable_rows


def build_mapping_output(
    registry: dict[str, Any], observed_map_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    counts: dict[tuple[str, str, str], int] = defaultdict(int)
    for row in observed_map_rows:
        counts[
            (row["raw_code"], row["normalized_code"], row["canonical_code"])
        ] += 1
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in registry["alias_rows"] + observed_map_rows:
        key = (
            row.get("raw_code", ""),
            row.get("normalized_code", ""),
            row.get("canonical_code", ""),
        )
        merged[key] = {
            "raw_code": row.get("raw_code", ""),
            "normalized_code": row.get("normalized_code", ""),
            "canonical_code": row.get("canonical_code", ""),
            "center_name": row.get("center_name", ""),
            "region": row.get("region", ""),
            "mapping_status": row.get("mapping_status", ""),
            "observation_count": counts.get(key, 0),
        }
    output = list(merged.values())
    for item in output:
        canonical = item["canonical_code"]
        if canonical and not item["center_name"]:
            center = registry["centers_by_code"].get(canonical, {})
            item["center_name"] = center.get("center_name", "")
            item["region"] = center.get("region", "")
    if registry["ambiguous"]:
        for normalized, canonical_codes in registry["ambiguous"].items():
            output.append(
                {
                    "raw_code": normalized,
                    "normalized_code": normalized,
                    "canonical_code": "",
                    "center_name": "",
                    "region": "",
                    "mapping_status": "unmappable",
                    "observation_count": 0,
                }
            )
    return sorted(
        output,
        key=lambda item: (
            item["mapping_status"] != "unmappable",
            item["normalized_code"],
            item["canonical_code"],
            item["raw_code"],
        ),
    )
