"""End-to-end offline component retrieval service."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .errors import BusinessError, business_error
from .imageops import SIGNATURE_DIM, cosine_similarity, visual_signature
from .layout_index import LayoutIndex
from .models import (
    REQUIRED_COMPONENT_FIELDS,
    Component,
    LayoutElement,
    LayoutRecord,
    ParsedQuery,
)
from .pngio import read_png
from .query_parser import parse_query
from .text_index import TextIndex


ROUTE_NAMES = ("text", "vision", "layout")


@dataclass(frozen=True)
class SearchConfig:
    top_k: int = 10
    recall_min: int = 8
    recall_max: int = 60
    text_recall_coefficient: float = 2.3
    vision_recall_coefficient: float = 2.0
    layout_recall_coefficient: float = 1.8
    popularity_floor: float = 0.0

    def route_limit(self, route: str, library_size: int) -> int:
        coefficient = {
            "text": self.text_recall_coefficient,
            "vision": self.vision_recall_coefficient,
            "layout": self.layout_recall_coefficient,
        }[route]
        raw_limit = math.ceil(coefficient * math.sqrt(max(library_size, 1)))
        return max(self.recall_min, min(self.recall_max, raw_limit))

    def cutoff_definition(self, route: str, library_size: int) -> dict[str, Any]:
        coefficient = {
            "text": self.text_recall_coefficient,
            "vision": self.vision_recall_coefficient,
            "layout": self.layout_recall_coefficient,
        }[route]
        return {
            "formula": (
                "max(min_cap, min(max_cap, ceil(coefficient * sqrt(library_size))))"
            ),
            "coefficient": coefficient,
            "library_size": library_size,
            "min_cap": self.recall_min,
            "max_cap": self.recall_max,
            "result": self.route_limit(route, library_size),
        }


@dataclass
class IngestionResult:
    components: list[Component]
    signatures: dict[str, np.ndarray]
    errors: list[dict[str, Any]]


class RetrievalService:
    def __init__(
        self,
        components: Iterable[Component],
        visual_signatures: dict[str, np.ndarray],
        data_root: str | Path = "",
        config: SearchConfig | None = None,
        ingestion_errors: list[dict[str, Any]] | None = None,
    ) -> None:
        self.components = list(components)
        self.by_id = {component.component_id: component for component in self.components}
        self.visual_signatures = visual_signatures
        self.data_root = Path(data_root)
        self.config = config or SearchConfig()
        self.ingestion_errors = ingestion_errors or []
        self.text_index = TextIndex(self.components)
        self.layout_index = LayoutIndex(self.components)
        self._popularity_range = self._compute_popularity_range()

    @classmethod
    def from_files(
        cls,
        component_file: str | Path,
        data_root: str | Path = "",
        config: SearchConfig | None = None,
    ) -> "RetrievalService":
        root = Path(data_root) if str(data_root) else Path(component_file).parent
        ingestion = load_components(component_file, root)
        return cls(
            components=ingestion.components,
            visual_signatures=ingestion.signatures,
            data_root=root,
            config=config,
            ingestion_errors=ingestion.errors,
        )

    def search(
        self,
        raw_query: dict[str, Any],
        enabled_routes: Iterable[str] = ROUTE_NAMES,
    ) -> dict[str, Any]:
        query_id = ""
        try:
            query_id = _query_identifier(raw_query)
            return self._search(raw_query, enabled_routes)
        except BusinessError as error:
            if not error.trace_id:
                error.trace_id = query_id
            return _error_response(query_id, error)
        except Exception as exc:
            wrapped = business_error(
                "E_QUERY_INVALID",
                trace_id=query_id,
                reason=str(exc),
                exception_type=type(exc).__name__,
            )
            return _error_response(query_id, wrapped)

    def search_batch(
        self,
        queries: Iterable[dict[str, Any]],
        enabled_routes: Iterable[str] = ROUTE_NAMES,
    ) -> dict[str, Any]:
        routes = tuple(enabled_routes)
        results = []
        errors = []
        for index, query in enumerate(queries):
            response = self.search(query, enabled_routes=routes)
            results.append(response)
            if not response.get("ok", False):
                error = dict(response["error"])
                error["batch_index"] = index
                errors.append(error)
        return {
            "library_size": len(self.components),
            "route_flags": sorted(set(routes)),
            "result_count": len(results),
            "success_count": len(results) - len(errors),
            "error_count": len(errors),
            "results": results,
            "errors": errors,
            "component_ingestion_errors": self.ingestion_errors,
        }

    def _search(
        self,
        raw_query: dict[str, Any],
        enabled_routes: Iterable[str],
    ) -> dict[str, Any]:
        if not self.components:
            raise business_error("E_INDEX_EMPTY")
        routes = sorted(set(str(route) for route in enabled_routes))
        unknown_routes = set(routes) - set(ROUTE_NAMES)
        if unknown_routes:
            raise business_error(
                "E_UNSUPPORTED_ROUTE",
                unknown_routes=sorted(unknown_routes),
            )
        if not routes:
            raise business_error(
                "E_UNSUPPORTED_ROUTE",
                reason="at least one route must be enabled",
            )
        parsed = parse_query(raw_query, data_root=str(self.data_root))
        trace_id = parsed.query_id or "query"

        top_k = _parse_top_k(raw_query.get("top_k"), self.config.top_k, trace_id)
        screenshot_image: np.ndarray | None = None
        screenshot_signature: np.ndarray | None = None
        if parsed.screenshot:
            screenshot_path = self._resolve_path(parsed.screenshot)
            screenshot_image = read_png(screenshot_path)
            screenshot_signature = visual_signature(screenshot_image)

        route_results: dict[str, dict[str, Any]] = {}
        route_limits = {
            route: self.config.route_limit(route, len(self.components))
            for route in ROUTE_NAMES
        }

        if "text" in routes and parsed.normalized_text:
            route_results["text"] = self._text_route(
                parsed.normalized_text, route_limits["text"]
            )
        else:
            route_results["text"] = _disabled_route_result(
                "text", route_limits["text"], "text query is empty or route is off"
            )

        vision_reason = None
        if parsed.disable_vision:
            vision_reason = "vision_explicitly_disabled"
        elif not parsed.screenshot:
            vision_reason = "no_screenshot_input"
        elif "vision" not in routes:
            vision_reason = "vision_route_not_enabled"
        if vision_reason:
            route_results["vision"] = _disabled_route_result(
                "vision", route_limits["vision"], vision_reason
            )
        else:
            route_results["vision"] = self._vision_route(
                screenshot_signature,
                route_limits["vision"],
                screenshot_image,
            )

        if "layout" in routes and parsed.layout_target:
            route_results["layout"] = self._layout_route(
                parsed.layout_target, route_limits["layout"]
            )
        else:
            route_results["layout"] = _disabled_route_result(
                "layout", route_limits["layout"], "layout target is empty or route is off"
            )

        merged = _merge_route_hits(route_results, routes)
        fallbacks: list[str] = []
        if parsed.conflicts:
            fallbacks.append("constraint_conflict_text_authoritative")
        if parsed.disable_vision:
            fallbacks.append("vision_explicitly_disabled")
        elif not parsed.screenshot:
            fallbacks.append("no_screenshot_input")
        elif "vision" not in routes:
            fallbacks.append("vision_route_not_enabled")
        if routes == ["text"]:
            fallbacks.append("text_only_baseline")

        weights, weight_evidence = _dynamic_weights(
            parsed=parsed,
            routes=routes,
            has_screenshot=bool(parsed.screenshot),
            visual_available=bool(
                screenshot_signature is not None
                and not parsed.disable_vision
                and not parsed.conflicts
            ),
        )
        fallback_path = _fallback_path(parsed, routes, parsed.conflicts)
        scored = self._score_candidates(merged["candidates"], parsed, weights)
        ranked = sorted(
            scored,
            key=lambda item: (
                -item["score"],
                -item["score_decomposition"]["popularity"]["raw"],
                item["component_id"],
            ),
        )
        top = ranked[:top_k]

        route_stats = {}
        for route in ROUTE_NAMES:
            data = route_results[route]
            hit_count = len(data.get("hits", []))
            top_count = sum(
                1 for item in top if route in item["evidence"]["participating_routes"]
            )
            route_stats[route] = {
                "enabled": route in routes and not data.get("disabled", False),
                "cutoff": self.config.cutoff_definition(route, len(self.components)),
                "candidate_count": hit_count,
                "deduplicated_topk_contribution": top_count,
                "disabled_reason": data.get("reason"),
            }
            if route == "text" and data.get("mode_stats"):
                route_stats[route]["tokenization"] = data["mode_stats"]
            if route == "layout" and data.get("distance_definition"):
                route_stats[route]["distance_definition"] = data[
                    "distance_definition"
                ]
            if route == "vision" and data.get("signature"):
                route_stats[route]["signature"] = data["signature"]

        merged_candidates = []
        for component_id, candidate in merged["candidates"].items():
            merged_candidates.append(
                {
                    "component_id": component_id,
                    "sources": [route for route in ROUTE_NAMES if route in candidate["routes"]],
                    "route_scores": {
                        route: round(float(value["score"]), 6)
                        for route, value in candidate["routes"].items()
                    },
                }
            )
        merged_candidates.sort(
            key=lambda item: (-len(item["sources"]), item["component_id"])
        )

        return {
            "ok": True,
            "query_id": parsed.query_id,
            "query": parsed.to_dict(),
            "route_flags": routes,
            "ranking": {
                "fallback_path": fallback_path,
                "fallbacks": fallbacks,
                "weights": {
                    route: round(float(value), 6)
                    for route, value in weights.items()
                },
                "weight_evidence": weight_evidence,
                "score_formula": (
                    "sum(weight[feature] * normalised_feature[feature])"
                ),
                "top_k": top_k,
            },
            "recall": {
                "raw_route_hits": merged["raw_route_hits"],
                "merged_candidate_count": len(merged["candidates"]),
                "duplicate_contributions_merged": merged["duplicates_merged"],
                "per_route": route_stats,
                "merged_candidates": merged_candidates,
            },
            "results": top,
            "warnings": [conflict.to_dict() for conflict in parsed.conflicts],
            "error": None,
        }

    def _text_route(self, text: str, limit: int) -> dict[str, Any]:
        result = self.text_index.search(text, limit)
        hits = []
        for hit in result["hits"]:
            item = dict(hit)
            evidence = dict(item["evidence"])
            evidence["rank"] = len(hits) + 1
            evidence["cutoff"] = limit
            item["evidence"] = evidence
            hits.append(item)
        result["hits"] = hits
        return result

    def _vision_route(
        self,
        query_signature: np.ndarray | None,
        limit: int,
        screenshot_image: np.ndarray | None,
    ) -> dict[str, Any]:
        if query_signature is None:
            return _disabled_route_result("vision", limit, "screenshot_signature_missing")
        scored = []
        for component in self.components:
            signature = self.visual_signatures.get(component.component_id)
            if signature is None:
                continue
            scored.append(
                (
                    component.component_id,
                    cosine_similarity(query_signature, signature),
                )
            )
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        hits = []
        for rank, (component_id, score) in enumerate(scored[:limit], start=1):
            hits.append(
                {
                    "component_id": component_id,
                    "score": round(float(score), 6),
                    "evidence": {
                        "cosine_similarity": round(float(score), 6),
                        "rank": rank,
                        "cutoff": limit,
                        "grid": {"rows": 3, "cols": 4, "color_bins": 4},
                    },
                }
            )
        return {
            "hits": hits,
            "signature": {
                "dimension": SIGNATURE_DIM,
                "query_image_shape": list(screenshot_image.shape) if screenshot_image is not None else None,
                "fixed_scale": {"width": 64, "height": 48},
                "grid": {"rows": 3, "cols": 4, "color_bins_per_channel": 4},
                "components": (
                    "per-cell joint RGB histogram (64 bins) + mean edge density "
                    "(1 bin), then L2 normalised"
                ),
                "scaling_note": (
                    "bilinear fixed-size scaling preserves coarse colour regions; "
                    "small grid cells increase spatial discrimination but become "
                    "more sensitive to crops and 1-2px shifts"
                ),
            },
        }

    def _layout_route(
        self, target: tuple[LayoutElement, ...], limit: int
    ) -> dict[str, Any]:
        result = self.layout_index.search(target, limit)
        for rank, hit in enumerate(result["hits"], start=1):
            hit["evidence"]["rank"] = rank
            hit["evidence"]["cutoff"] = limit
        return result

    def _score_candidates(
        self,
        candidates: dict[str, dict[str, Any]],
        parsed: ParsedQuery,
        weights: dict[str, float],
    ) -> list[dict[str, Any]]:
        output = []
        for component_id, candidate in candidates.items():
            component = self.by_id[component_id]
            text_score = _route_score(candidate, "text")
            vision_score = _route_score(candidate, "vision")
            layout_score = _route_score(candidate, "layout")
            constraint = _constraint_satisfaction(parsed.constraints, component)
            popularity = self._normalise_popularity(component.popularity)
            features = {
                "text_match": {
                    "raw": round(text_score, 6),
                    "weight": round(weights["text_match"], 6),
                    "weighted": round(text_score * weights["text_match"], 6),
                },
                "visual_similarity": {
                    "raw": round(vision_score, 6),
                    "weight": round(weights["visual_similarity"], 6),
                    "weighted": round(vision_score * weights["visual_similarity"], 6),
                },
                "layout_similarity": {
                    "raw": round(layout_score, 6),
                    "weight": round(weights["layout_similarity"], 6),
                    "weighted": round(layout_score * weights["layout_similarity"], 6),
                },
                "constraint_satisfaction": {
                    "raw": round(constraint["score"], 6),
                    "weight": round(weights["constraint_satisfaction"], 6),
                    "weighted": round(
                        constraint["score"] * weights["constraint_satisfaction"], 6
                    ),
                    "details": constraint["details"],
                },
                "popularity": {
                    "raw": round(popularity, 6),
                    "weight": round(weights["popularity"], 6),
                    "weighted": round(popularity * weights["popularity"], 6),
                },
            }
            total = sum(feature["weighted"] for feature in features.values())
            participating_routes = [
                route for route in ROUTE_NAMES if route in candidate["routes"]
            ]
            result = {
                "component_id": component_id,
                "name": component.name,
                "description": component.description,
                "tags": list(component.tags),
                "attributes": component.attributes,
                "thumbnail": component.thumbnail,
                "score": round(float(total), 6),
                "score_decomposition": features,
                "evidence": {
                    "participating_routes": participating_routes,
                    "routes": {
                        route: (
                            {
                                "participated": True,
                                **candidate["routes"][route],
                            }
                            if route in candidate["routes"]
                            else {
                                "participated": False,
                                "reason": "not_recalled_by_route_cutoff",
                            }
                        )
                        for route in ROUTE_NAMES
                    },
                },
            }
            output.append(result)
        return output

    def _compute_popularity_range(self) -> tuple[float, float]:
        if not self.components:
            return 0.0, 1.0
        values = [float(component.popularity) for component in self.components]
        return min(values), max(values)

    def _normalise_popularity(self, value: float) -> float:
        low, high = self._popularity_range
        if high <= low:
            return 0.5
        return float(np.clip((float(value) - low) / (high - low), 0.0, 1.0))

    def _resolve_path(self, value: str) -> Path:
        path = Path(value)
        if path.is_absolute():
            return path
        return self.data_root / path


def load_components(
    component_file: str | Path, data_root: str | Path
) -> IngestionResult:
    root = Path(data_root)
    components: list[Component] = []
    signatures: dict[str, np.ndarray] = {}
    errors: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    path = Path(component_file)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception as exc:
        return IngestionResult(
            components=[],
            signatures={},
            errors=[
                business_error(
                    "E_COMPONENT_INVALID",
                    line=0,
                    reason=f"cannot read component file: {exc}",
                ).to_dict()
            ],
        )
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(
                business_error(
                    "E_COMPONENT_INVALID",
                    line=line_number,
                    component_id="",
                    reason=f"invalid JSON: {exc}",
                ).to_dict()
            )
            continue
        component_id = str(record.get("component_id", "")) if isinstance(record, dict) else ""
        try:
            component, signature = _load_component_record(record, root, seen_ids)
            components.append(component)
            signatures[component.component_id] = signature
            seen_ids.add(component.component_id)
        except BusinessError as error:
            error.details.setdefault("line", line_number)
            error.details.setdefault("component_id", component_id)
            errors.append(error.to_dict())
    return IngestionResult(components=components, signatures=signatures, errors=errors)


def _load_component_record(
    record: Any, root: Path, seen_ids: set[str]
) -> tuple[Component, np.ndarray]:
    if not isinstance(record, dict):
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="component record must be an object",
        )
    missing = [
        field for field in REQUIRED_COMPONENT_FIELDS if field not in record
    ]
    if missing:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="missing required fields",
            missing_fields=missing,
        )
    component_id = str(record["component_id"]).strip()
    if not component_id:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="component_id must not be empty",
        )
    if component_id in seen_ids:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="duplicate component_id",
            duplicate_component_id=component_id,
        )
    name = record["name"]
    description = record["description"]
    tags = record["tags"]
    if not isinstance(name, str) or not name.strip():
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="name must be a non-empty string",
        )
    if not isinstance(description, str) or not description.strip():
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="description must be a non-empty string",
        )
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="tags must be a list of strings",
        )
    if not isinstance(record["attributes"], dict):
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="attributes must be an object",
        )
    thumbnail = record["thumbnail"]
    layout_path = record["layout_path"]
    if not isinstance(thumbnail, str) or not thumbnail:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="thumbnail must be a path string",
        )
    if not isinstance(layout_path, str) or not layout_path:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="layout_path must be a path string",
        )

    layout = _load_layout(root / layout_path, component_id)
    thumbnail_path = root / thumbnail
    try:
        image = read_png(thumbnail_path)
        signature = visual_signature(image)
    except BusinessError as error:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="thumbnail cannot be decoded",
            component_id=component_id,
            source_error=error.to_dict(),
        ) from error
    except Exception as error:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason=f"thumbnail signature failed: {error}",
            component_id=component_id,
        ) from error

    popularity_raw = record.get("popularity", 0.0)
    try:
        popularity = float(popularity_raw)
    except (TypeError, ValueError) as exc:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="popularity must be numeric",
            component_id=component_id,
        ) from exc
    component = Component(
        component_id=component_id,
        name=name.strip(),
        description=description.strip(),
        tags=tuple(tags),
        thumbnail=thumbnail,
        layout_path=layout_path,
        attributes=dict(record["attributes"]),
        popularity=popularity,
        layout=layout,
    )
    return component, signature


def _load_layout(path: Path, component_id: str) -> LayoutRecord:
    if not path.exists():
        raise business_error(
            "E_COMPONENT_INVALID",
            reason="layout file not found",
            component_id=component_id,
            path=str(path),
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise business_error(
            "E_COMPONENT_INVALID",
            reason=f"layout JSON cannot be read: {exc}",
            component_id=component_id,
        ) from exc
    if isinstance(payload, list):
        raw_elements = payload
    elif isinstance(payload, dict):
        raw_elements = payload.get("elements")
    else:
        raw_elements = None
    if raw_elements is None or raw_elements == []:
        raise business_error(
            "E_EMPTY_LAYOUT",
            component_id=component_id,
            path=str(path),
        )
    if not isinstance(raw_elements, list):
        raise business_error(
            "E_LAYOUT_INVALID",
            reason="layout elements must be a list",
            component_id=component_id,
        )
    elements = []
    for index, item in enumerate(raw_elements):
        if not isinstance(item, dict):
            raise business_error(
                "E_LAYOUT_INVALID",
                reason="layout element must be an object",
                element_index=index,
                component_id=component_id,
            )
        bbox = item.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            raise business_error(
                "E_LAYOUT_INVALID",
                reason="bbox must contain four numbers",
                element_index=index,
                component_id=component_id,
            )
        try:
            x, y, width, height = (float(value) for value in bbox)
        except (TypeError, ValueError) as exc:
            raise business_error(
                "E_LAYOUT_INVALID",
                reason="bbox contains non-numeric value",
                element_index=index,
                component_id=component_id,
            ) from exc
        if not all(math.isfinite(value) for value in (x, y, width, height)):
            raise business_error(
                "E_LAYOUT_INVALID",
                reason="bbox contains non-finite value",
                element_index=index,
                component_id=component_id,
            )
        if width <= 0 or height <= 0:
            raise business_error(
                "E_LAYOUT_INVALID",
                reason="bbox width and height must be positive",
                element_index=index,
                component_id=component_id,
            )
        if x < -1e-6 or y < -1e-6 or x + width > 1.000001 or y + height > 1.000001:
            raise business_error(
                "E_LAYOUT_INVALID",
                reason="relative bbox must stay inside [0, 1]",
                element_index=index,
                component_id=component_id,
            )
        elements.append(
            LayoutElement(role=str(item.get("role", "other")), bbox=(x, y, width, height))
        )
    return LayoutRecord(component_id=component_id, elements=tuple(elements))


def _query_identifier(raw_query: Any) -> str:
    if isinstance(raw_query, dict):
        return str(raw_query.get("query_id") or raw_query.get("id") or "")
    return ""


def _parse_top_k(raw_value: Any, default: int, trace_id: str) -> int:
    if raw_value is None:
        return max(1, min(50, int(default)))
    if isinstance(raw_value, bool):
        raise business_error(
            "E_QUERY_INVALID", trace_id=trace_id, reason="top_k must be an integer"
        )
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise business_error(
            "E_QUERY_INVALID", trace_id=trace_id, reason="top_k must be an integer"
        ) from exc
    if value < 1 or value > 100:
        raise business_error(
            "E_QUERY_INVALID",
            trace_id=trace_id,
            reason="top_k must be between 1 and 100",
        )
    return value


def _disabled_route_result(route: str, limit: int, reason: str) -> dict[str, Any]:
    return {
        "hits": [],
        "disabled": True,
        "reason": reason,
        "cutoff": limit,
    }


def _merge_route_hits(
    route_results: dict[str, dict[str, Any]], routes: list[str]
) -> dict[str, Any]:
    candidates: dict[str, dict[str, Any]] = {}
    raw_hit_count = 0
    for route in routes:
        data = route_results.get(route, {})
        if data.get("disabled"):
            continue
        for hit in data.get("hits", []):
            raw_hit_count += 1
            component_id = hit["component_id"]
            candidate = candidates.setdefault(
                component_id,
                {
                    "component_id": component_id,
                    "routes": {},
                },
            )
            if route in candidate["routes"]:
                continue
            candidate["routes"][route] = {
                "score": float(hit["score"]),
                "rank": int(hit.get("evidence", {}).get("rank", 0)),
                "cutoff": int(hit.get("evidence", {}).get("cutoff", 0)),
                "details": hit.get("evidence", {}),
            }
    return {
        "candidates": candidates,
        "raw_route_hits": raw_hit_count,
        "duplicates_merged": max(0, raw_hit_count - len(candidates)),
    }


def _route_score(candidate: dict[str, Any], route: str) -> float:
    item = candidate["routes"].get(route)
    return float(item["score"]) if item else 0.0


def _constraint_satisfaction(
    constraints: dict[str, Any], component: Component
) -> dict[str, Any]:
    if not constraints:
        return {
            "score": 1.0,
            "details": {
                "matched": [],
                "violated": [],
                "note": "no explicit constraints",
            },
        }
    matched = []
    violated = []
    field_importance = {
        "component_type": 0.22,
        "primary_color": 0.25,
        "rounded": 0.17,
        "subtitle": 0.17,
        "orientation": 0.16,
    }
    active_weights = {
        field: field_importance.get(field, 0.12) for field in constraints
    }
    total_weight = sum(active_weights.values())
    satisfied_weight = 0.0
    for field, expected in constraints.items():
        actual = component.attributes.get(field)
        field_weight = active_weights[field]
        if actual == expected:
            satisfied_weight += field_weight
            matched.append(
                {
                    "field": field,
                    "expected": expected,
                    "actual": actual,
                    "importance": round(field_weight, 4),
                }
            )
        else:
            violated.append(
                {
                    "field": field,
                    "expected": expected,
                    "actual": actual,
                    "importance": round(field_weight, 4),
                }
            )
    return {
        "score": (
            0.0
            if any(
                item["field"] in ("component_type", "type")
                for item in violated
            )
            else (satisfied_weight / total_weight if total_weight else 1.0)
        ),
        "details": {
            "matched": matched,
            "violated": violated,
            "hard_type_mismatch": any(
                item["field"] in ("component_type", "type")
                for item in violated
            ),
            "weighted_match": round(satisfied_weight, 6),
            "active_weight": round(total_weight, 6),
        },
    }


BASE_WEIGHTS: dict[str, dict[str, float]] = {
    "text": {
        "text_match": 0.66,
        "visual_similarity": 0.0,
        "layout_similarity": 0.14,
        "constraint_satisfaction": 0.17,
        "popularity": 0.03,
    },
    "text_layout": {
        "text_match": 0.55,
        "visual_similarity": 0.0,
        "layout_similarity": 0.22,
        "constraint_satisfaction": 0.20,
        "popularity": 0.03,
    },
    "text_visual": {
        "text_match": 0.35,
        "visual_similarity": 0.25,
        "layout_similarity": 0.10,
        "constraint_satisfaction": 0.25,
        "popularity": 0.05,
    },
    "visual": {
        "text_match": 0.0,
        "visual_similarity": 0.63,
        "layout_similarity": 0.10,
        "constraint_satisfaction": 0.20,
        "popularity": 0.07,
    },
}


def _dynamic_weights(
    parsed: ParsedQuery,
    routes: list[str],
    has_screenshot: bool,
    visual_available: bool,
) -> tuple[dict[str, float], dict[str, Any]]:
    base = dict(BASE_WEIGHTS.get(parsed.query_type, BASE_WEIGHTS["text"]))
    removed = []
    if not parsed.normalized_text or "text" not in routes:
        removed.append({"feature": "text_match", "reason": "text_unavailable"})
        base["text_match"] = 0.0
    if (
        not has_screenshot
        or "vision" not in routes
        or not visual_available
        or bool(parsed.conflicts)
    ):
        reason = (
            "constraint_conflict_text_authoritative"
            if parsed.conflicts
            else "vision_unavailable"
        )
        removed.append({"feature": "visual_similarity", "reason": reason})
        base["visual_similarity"] = 0.0
    if not parsed.layout_target or "layout" not in routes:
        removed.append({"feature": "layout_similarity", "reason": "layout_unavailable"})
        base["layout_similarity"] = 0.0
    total = sum(base.values())
    if total <= 0:
        base = {
            "text_match": 0.0,
            "visual_similarity": 0.0,
            "layout_similarity": 0.0,
            "constraint_satisfaction": 0.9,
            "popularity": 0.1,
        }
        total = 1.0
        removed.append(
            {"feature": "all_route_features", "reason": "constraint_popularity_fallback"}
        )
    normalised = {name: value / total for name, value in base.items()}
    return normalised, {
        "base_query_type": parsed.query_type,
        "removed_zero_weight_features": removed,
        "renormalised_after_removal": bool(removed),
        "sum": round(sum(normalised.values()), 6),
    }


def _fallback_path(
    parsed: ParsedQuery, routes: list[str], conflicts: list[Any]
) -> str:
    if routes == ["text"]:
        return "text_only_baseline"
    if conflicts:
        return "degraded_conflict_text_authoritative"
    if parsed.disable_vision:
        return "degraded_vision_explicitly_disabled"
    if not parsed.screenshot:
        return "text_layout_fusion"
    if "vision" not in routes:
        return "degraded_no_visual_route"
    return "full_fusion"


def _error_response(query_id: str, error: BusinessError) -> dict[str, Any]:
    return {
        "ok": False,
        "query_id": query_id or error.trace_id,
        "error": error.to_dict(),
        "results": [],
        "recall": None,
        "ranking": None,
    }
