"""Layer definition parsing, validation, and interval assignment."""

from __future__ import annotations

import json
import math
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = "1"


class DefinitionError(ValueError):
    """Raised when a layer definition is internally inconsistent."""


def normalize_token(value: Any) -> str:
    """Normalize labels and keywords without changing their chemical meaning."""

    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).strip()
    return " ".join(text.split())


def comparison_key(value: Any) -> str:
    return normalize_token(value).casefold()


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = comparison_key(value)
    if normalized in {"1", "true", "yes", "y", "是", "需要", "critical"}:
        return True
    if normalized in {"0", "false", "no", "n", "否", "不需要"}:
        return False
    raise DefinitionError(f"cannot parse boolean value: {value!r}")


def _as_float(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DefinitionError(f"{name} must be a number, got {value!r}") from exc
    if not math.isfinite(number):
        raise DefinitionError(f"{name} must be finite, got {value!r}")
    return number


def _terms(*values: Any) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value is None:
            continue
        candidates = value if isinstance(value, (list, tuple, set)) else [value]
        for candidate in candidates:
            normalized = normalize_token(candidate)
            key = comparison_key(normalized)
            if normalized and key not in seen:
                seen.add(key)
                result.append(normalized)
    return tuple(result)


@dataclass(frozen=True)
class BackboneDefinition:
    canonical: str
    label: str
    synonyms: tuple[str, ...]
    text_keywords: tuple[str, ...]
    critical: bool = False

    @property
    def all_names(self) -> tuple[str, ...]:
        return _terms(self.canonical, self.label, self.synonyms)

    @property
    def all_text_terms(self) -> tuple[str, ...]:
        return _terms(self.canonical, self.label, self.synonyms, self.text_keywords)


@dataclass(frozen=True)
class IntervalDefinition:
    interval_id: str
    label: str
    minimum: float | None
    maximum: float | None
    include_minimum: bool
    include_maximum: bool
    text_keywords: tuple[str, ...]
    critical: bool = False

    def contains(self, value: float) -> bool:
        lower_ok = self.minimum is None or (
            value >= self.minimum if self.include_minimum else value > self.minimum
        )
        upper_ok = self.maximum is None or (
            value <= self.maximum if self.include_maximum else value < self.maximum
        )
        return lower_ok and upper_ok

    @property
    def boundary_text(self) -> str:
        lower = "-∞" if self.minimum is None else _format_number(self.minimum)
        upper = "+∞" if self.maximum is None else _format_number(self.maximum)
        left = "[" if self.include_minimum else "("
        right = "]" if self.include_maximum else ")"
        return f"{left}{lower}, {upper}{right}"

    @property
    def all_text_terms(self) -> tuple[str, ...]:
        return _terms(self.label, self.interval_id, self.text_keywords, self.boundary_text)


@dataclass(frozen=True)
class ReferenceCell:
    backbone: str
    psa_interval: str
    mw_interval: str
    share: float
    threshold: float
    critical: bool = False
    raw_weight: float | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.backbone, self.psa_interval, self.mw_interval)


@dataclass(frozen=True)
class VerdictPolicy:
    not_usable_aggregate_coverage: float = 0.80
    caution_aggregate_coverage: float = 0.95
    not_usable_sparse_rate: float = 0.25
    caution_sparse_rate: float = 0.05
    not_usable_unlayerable_rate: float = 0.05
    not_usable_critical_gap: bool = True


@dataclass(frozen=True)
class CoverageConfig:
    min_coverage_score: float = 0.75
    smoothing_alpha: float = 0.5
    model_concentration_threshold: float = 0.60
    verdict: VerdictPolicy = field(default_factory=VerdictPolicy)


def _parse_interval(
    payload: Mapping[str, Any],
    kind: str,
) -> IntervalDefinition:
    interval_id = normalize_token(payload.get("id") or payload.get("interval_id"))
    if not interval_id:
        raise DefinitionError(f"{kind} interval is missing id")
    label = normalize_token(payload.get("label")) or interval_id
    minimum = payload.get("min", payload.get("minimum"))
    maximum = payload.get("max", payload.get("maximum"))
    if minimum is None and maximum is None:
        raise DefinitionError(f"{kind} interval {interval_id!r} has no boundaries")
    minimum_value = None if minimum is None else _as_float(minimum, f"{kind}.{interval_id}.min")
    maximum_value = None if maximum is None else _as_float(maximum, f"{kind}.{interval_id}.max")
    if minimum_value is not None and maximum_value is not None and minimum_value >= maximum_value:
        raise DefinitionError(
            f"{kind} interval {interval_id!r} requires min < max"
        )
    include_minimum = _as_bool(payload.get("include_min", payload.get("include_minimum")), True)
    include_maximum = _as_bool(payload.get("include_max", payload.get("include_maximum")), False)
    keywords = _terms(payload.get("text_keywords"), payload.get("keywords"))
    return IntervalDefinition(
        interval_id=interval_id,
        label=label,
        minimum=minimum_value,
        maximum=maximum_value,
        include_minimum=include_minimum,
        include_maximum=include_maximum,
        text_keywords=keywords,
        critical=_as_bool(payload.get("critical"), False),
    )


def _intervals_overlap(left: IntervalDefinition, right: IntervalDefinition) -> bool:
    lower = left.minimum
    lower_inclusive = False
    if lower is None:
        lower = right.minimum
        lower_inclusive = left.include_minimum or right.include_minimum
    elif right.minimum is not None:
        lower = max(lower, right.minimum)
        if left.minimum == right.minimum:
            lower_inclusive = left.include_minimum and right.include_minimum
        else:
            lower_inclusive = (
                left.include_minimum if left.minimum > right.minimum else right.include_minimum
            )
    else:
        lower_inclusive = left.include_minimum

    upper = left.maximum
    upper_inclusive = False
    if upper is None:
        upper = right.maximum
        upper_inclusive = left.include_maximum or right.include_maximum
    elif right.maximum is not None:
        upper = min(upper, right.maximum)
        if left.maximum == right.maximum:
            upper_inclusive = left.include_maximum and right.include_maximum
        else:
            upper_inclusive = (
                left.include_maximum if left.maximum < right.maximum else right.include_maximum
            )
    else:
        upper_inclusive = left.include_maximum

    if lower is None or upper is None:
        return True
    if lower < upper:
        return True
    if lower == upper:
        return lower_inclusive and upper_inclusive
    return False


def _validate_intervals(
    intervals: Iterable[IntervalDefinition],
    kind: str,
) -> tuple[IntervalDefinition, ...]:
    result = tuple(intervals)
    if not result:
        raise DefinitionError(f"{kind} intervals cannot be empty")
    ids: set[str] = set()
    for interval in result:
        if comparison_key(interval.interval_id) in ids:
            raise DefinitionError(f"duplicate {kind} interval id: {interval.interval_id!r}")
        ids.add(comparison_key(interval.interval_id))
    for index, left in enumerate(result):
        for right in result[index + 1 :]:
            if _intervals_overlap(left, right):
                raise DefinitionError(
                    f"{kind} intervals overlap: {left.interval_id!r} and {right.interval_id!r}"
                )
    return result


def _format_number(value: float) -> str:
    if math.isclose(value, round(value), rel_tol=0.0, abs_tol=1e-9):
        return str(int(round(value)))
    return f"{value:g}"


def _parse_config(payload: Mapping[str, Any] | None, attribution_payload: Mapping[str, Any] | None) -> CoverageConfig:
    payload = payload or {}
    attribution_payload = attribution_payload or {}
    min_score = _as_float(payload.get("min_coverage_score", payload.get("threshold", 0.75)), "coverage.min_coverage_score")
    smoothing = _as_float(payload.get("smoothing_alpha", 0.5), "coverage.smoothing_alpha")
    concentration = _as_float(
        attribution_payload.get(
            "model_concentration_threshold",
            payload.get("model_concentration_threshold", 0.60),
        ),
        "attribution.model_concentration_threshold",
    )
    if not 0.0 <= min_score <= 1.0:
        raise DefinitionError("coverage.min_coverage_score must be between 0 and 1")
    if smoothing <= 0:
        raise DefinitionError("coverage.smoothing_alpha must be positive")
    if not 0.0 <= concentration <= 1.0:
        raise DefinitionError("attribution.model_concentration_threshold must be between 0 and 1")

    verdict_payload = payload.get("verdict", {})
    if not isinstance(verdict_payload, Mapping):
        raise DefinitionError("coverage.verdict must be an object")
    verdict = VerdictPolicy(
        not_usable_aggregate_coverage=_as_float(
            verdict_payload.get("not_usable_aggregate_coverage", 0.80),
            "coverage.verdict.not_usable_aggregate_coverage",
        ),
        caution_aggregate_coverage=_as_float(
            verdict_payload.get("caution_aggregate_coverage", 0.95),
            "coverage.verdict.caution_aggregate_coverage",
        ),
        not_usable_sparse_rate=_as_float(
            verdict_payload.get("not_usable_sparse_rate", 0.25),
            "coverage.verdict.not_usable_sparse_rate",
        ),
        caution_sparse_rate=_as_float(
            verdict_payload.get("caution_sparse_rate", 0.05),
            "coverage.verdict.caution_sparse_rate",
        ),
        not_usable_unlayerable_rate=_as_float(
            verdict_payload.get("not_usable_unlayerable_rate", 0.05),
            "coverage.verdict.not_usable_unlayerable_rate",
        ),
        not_usable_critical_gap=_as_bool(
            verdict_payload.get("not_usable_critical_gap"), True
        ),
    )
    return CoverageConfig(
        min_coverage_score=min_score,
        smoothing_alpha=smoothing,
        model_concentration_threshold=concentration,
        verdict=verdict,
    )


@dataclass(frozen=True)
class LayerDefinitions:
    schema_version: str
    backbones: tuple[BackboneDefinition, ...]
    psa_intervals: tuple[IntervalDefinition, ...]
    mw_intervals: tuple[IntervalDefinition, ...]
    reference_cells: Mapping[tuple[str, str, str], ReferenceCell]
    config: CoverageConfig
    source_path: str | None = None
    raw_document: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        backbone_by_name: dict[str, BackboneDefinition] = {}
        for backbone in self.backbones:
            for name in backbone.all_names:
                key = comparison_key(name)
                if key in backbone_by_name and backbone_by_name[key].canonical != backbone.canonical:
                    raise DefinitionError(
                        f"backbone synonym {name!r} maps to both "
                        f"{backbone_by_name[key].canonical!r} and {backbone.canonical!r}"
                    )
                backbone_by_name[key] = backbone
        if not self.reference_cells:
            raise DefinitionError("reference distribution cannot be empty")

    @property
    def backbone_lookup(self) -> dict[str, BackboneDefinition]:
        lookup: dict[str, BackboneDefinition] = {}
        for backbone in self.backbones:
            for name in backbone.all_names:
                lookup[comparison_key(name)] = backbone
        return lookup

    def resolve_backbone(self, raw_name: Any) -> BackboneDefinition | None:
        if raw_name is None:
            return None
        return self.backbone_lookup.get(comparison_key(raw_name))

    def resolve_psa(self, value: float) -> IntervalDefinition | None:
        for interval in self.psa_intervals:
            if interval.contains(value):
                return interval
        return None

    def resolve_mw(self, value: float) -> IntervalDefinition | None:
        for interval in self.mw_intervals:
            if interval.contains(value):
                return interval
        return None

    def backbone(self, canonical: str) -> BackboneDefinition:
        for item in self.backbones:
            if item.canonical == canonical:
                return item
        raise DefinitionError(f"unknown canonical backbone: {canonical!r}")

    def psa_interval(self, interval_id: str) -> IntervalDefinition:
        for item in self.psa_intervals:
            if item.interval_id == interval_id:
                return item
        raise DefinitionError(f"unknown PSA interval: {interval_id!r}")

    def mw_interval(self, interval_id: str) -> IntervalDefinition:
        for item in self.mw_intervals:
            if item.interval_id == interval_id:
                return item
        raise DefinitionError(f"unknown molecular-weight interval: {interval_id!r}")

    def reference_threshold(self, key: tuple[str, str, str]) -> float:
        cell = self.reference_cells.get(key)
        return self.config.min_coverage_score if cell is None else cell.threshold

    def to_canonical_json(self) -> str:
        payload = self.raw_document or {
            "schema_version": self.schema_version,
            "backbones": [
                {
                    "canonical": item.canonical,
                    "label": item.label,
                    "synonyms": list(item.synonyms),
                    "text_keywords": list(item.text_keywords),
                    "critical": item.critical,
                }
                for item in self.backbones
            ],
            "psa_intervals": [
                {
                    "id": item.interval_id,
                    "label": item.label,
                    "min": item.minimum,
                    "max": item.maximum,
                    "include_min": item.include_minimum,
                    "include_max": item.include_maximum,
                    "text_keywords": list(item.text_keywords),
                    "critical": item.critical,
                }
                for item in self.psa_intervals
            ],
            "mw_intervals": [
                {
                    "id": item.interval_id,
                    "label": item.label,
                    "min": item.minimum,
                    "max": item.maximum,
                    "include_min": item.include_minimum,
                    "include_max": item.include_maximum,
                    "text_keywords": list(item.text_keywords),
                    "critical": item.critical,
                }
                for item in self.mw_intervals
            ],
            "reference_distribution": [
                {
                    "backbone": cell.backbone,
                    "psa_interval": cell.psa_interval,
                    "mw_interval": cell.mw_interval,
                    "expected_share": cell.share,
                    "threshold": cell.threshold,
                    "critical": cell.critical,
                }
                for cell in sorted(self.reference_cells.values(), key=lambda item: item.key)
            ],
            "coverage": {
                "min_coverage_score": self.config.min_coverage_score,
                "smoothing_alpha": self.config.smoothing_alpha,
                "model_concentration_threshold": self.config.model_concentration_threshold,
            },
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise DefinitionError(f"definition file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise DefinitionError(f"invalid JSON in {path}: {exc}") from exc


def _interval_payloads(document: Mapping[str, Any], kind: str) -> list[Mapping[str, Any]]:
    direct_name = f"{kind}_intervals"
    direct = document.get(direct_name)
    if direct is not None:
        if not isinstance(direct, list):
            raise DefinitionError(f"{direct_name} must be an array")
        return direct
    nested = document.get("intervals")
    if isinstance(nested, Mapping):
        values = nested.get(kind)
        if not isinstance(values, list):
            raise DefinitionError(f"intervals.{kind} must be an array")
        return values
    raise DefinitionError(f"missing {direct_name}")


def _reference_payloads(
    document: Mapping[str, Any],
    explicit_reference: Mapping[str, Any] | None,
) -> list[Mapping[str, Any]]:
    if explicit_reference is not None:
        payload = explicit_reference
        if isinstance(payload, Mapping):
            for key in ("reference_distribution", "reference", "cells"):
                if isinstance(payload.get(key), list):
                    return payload[key]
        if isinstance(payload, list):
            return payload
        raise DefinitionError("reference file must contain a reference distribution array")
    for key in ("reference_distribution", "reference", "cells"):
        reference = document.get(key)
        if isinstance(reference, list):
            return reference
    raise DefinitionError("missing reference_distribution array")


def _parse_reference(
    reference_payloads: list[Mapping[str, Any]],
    backbones: tuple[BackboneDefinition, ...],
    psa_intervals: tuple[IntervalDefinition, ...],
    mw_intervals: tuple[IntervalDefinition, ...],
    config: CoverageConfig,
) -> dict[tuple[str, str, str], ReferenceCell]:
    if not reference_payloads:
        raise DefinitionError("reference distribution cannot be empty")
    backbone_lookup = {
        comparison_key(name): backbone
        for backbone in backbones
        for name in backbone.all_names
    }
    psa_lookup = {comparison_key(item.interval_id): item for item in psa_intervals}
    mw_lookup = {comparison_key(item.interval_id): item for item in mw_intervals}

    parsed: list[dict[str, Any]] = []
    mode: str | None = None
    for raw in reference_payloads:
        if not isinstance(raw, Mapping):
            raise DefinitionError("each reference cell must be an object")
        raw_backbone = normalize_token(raw.get("backbone"))
        raw_psa = normalize_token(raw.get("psa_interval") or raw.get("psa"))
        raw_mw = normalize_token(raw.get("mw_interval") or raw.get("mw"))
        backbone = backbone_lookup.get(comparison_key(raw_backbone))
        psa = psa_lookup.get(comparison_key(raw_psa))
        mw = mw_lookup.get(comparison_key(raw_mw))
        if backbone is None:
            raise DefinitionError(f"reference has unknown backbone: {raw_backbone!r}")
        if psa is None:
            raise DefinitionError(f"reference has unknown PSA interval: {raw_psa!r}")
        if mw is None:
            raise DefinitionError(f"reference has unknown MW interval: {raw_mw!r}")
        has_share = "expected_share" in raw or "share" in raw
        has_count = "expected_count" in raw or "count" in raw
        if has_share and has_count:
            raise DefinitionError(
                f"reference cell {raw_backbone}/{raw_psa}/{raw_mw} sets both share and count"
            )
        if not has_share and not has_count:
            raise DefinitionError(
                f"reference cell {raw_backbone}/{raw_psa}/{raw_mw} needs expected_share or expected_count"
            )
        raw_weight = _as_float(
            raw.get("expected_share", raw.get("share", raw.get("expected_count", raw.get("count"))))
            if not has_count
            else raw.get("expected_count", raw.get("count")),
            "reference weight",
        )
        current_mode = "share" if has_share else "count"
        if mode is None:
            mode = current_mode
        elif mode != current_mode:
            raise DefinitionError("reference distribution cannot mix shares and counts")
        if raw_weight < 0:
            raise DefinitionError("reference weights cannot be negative")
        parsed.append(
            {
                "backbone": backbone,
                "psa": psa,
                "mw": mw,
                "weight": raw_weight,
                "threshold": _as_float(
                    raw.get("threshold", config.min_coverage_score),
                    "reference threshold",
                ),
                "critical": _as_bool(raw.get("critical"), False),
            }
        )

    total_weight = sum(item["weight"] for item in parsed)
    if total_weight <= 0:
        raise DefinitionError("reference distribution weight must be positive")
    cells: dict[tuple[str, str, str], ReferenceCell] = {}
    for item in parsed:
        backbone = item["backbone"]
        psa = item["psa"]
        mw = item["mw"]
        key = (backbone.canonical, psa.interval_id, mw.interval_id)
        if key in cells:
            raise DefinitionError(f"duplicate reference cell: {key}")
        threshold = float(item["threshold"])
        if not 0.0 <= threshold <= 1.0:
            raise DefinitionError("reference cell threshold must be between 0 and 1")
        cells[key] = ReferenceCell(
            backbone=key[0],
            psa_interval=key[1],
            mw_interval=key[2],
            share=float(item["weight"]) / total_weight,
            threshold=threshold,
            critical=bool(item["critical"]) or backbone.critical or psa.critical or mw.critical,
            raw_weight=float(item["weight"]),
        )
    return cells


def load_definitions(
    path: str | Path,
    reference_path: str | Path | None = None,
) -> LayerDefinitions:
    """Load and validate a layer-definition JSON document."""

    definition_path = Path(path)
    document = _read_json(definition_path)
    if not isinstance(document, Mapping):
        raise DefinitionError("definition document must be an object")
    schema_version = normalize_token(document.get("schema_version")) or SCHEMA_VERSION

    backbone_payloads = document.get("backbones") or document.get("scaffolds")
    if not isinstance(backbone_payloads, list) or not backbone_payloads:
        raise DefinitionError("backbones must be a non-empty array")
    backbones: list[BackboneDefinition] = []
    canonical_keys: set[str] = set()
    for raw in backbone_payloads:
        if not isinstance(raw, Mapping):
            raise DefinitionError("each backbone must be an object")
        canonical = normalize_token(raw.get("canonical") or raw.get("id") or raw.get("name"))
        if not canonical:
            raise DefinitionError("backbone is missing canonical name")
        if comparison_key(canonical) in canonical_keys:
            raise DefinitionError(f"duplicate canonical backbone: {canonical!r}")
        canonical_keys.add(comparison_key(canonical))
        label = normalize_token(raw.get("label")) or canonical
        synonyms = _terms(raw.get("synonyms"), raw.get("aliases"))
        text_keywords = _terms(raw.get("text_keywords"), raw.get("keywords"))
        backbones.append(
            BackboneDefinition(
                canonical=canonical,
                label=label,
                synonyms=synonyms,
                text_keywords=text_keywords,
                critical=_as_bool(raw.get("critical"), False),
            )
        )

    psa_payloads = _interval_payloads(document, "psa")
    mw_payloads = _interval_payloads(document, "mw")
    psa_intervals = _validate_intervals(
        [_parse_interval(item, "psa") for item in psa_payloads],
        "PSA",
    )
    mw_intervals = _validate_intervals(
        [_parse_interval(item, "mw") for item in mw_payloads],
        "MW",
    )
    config = _parse_config(
        document.get("coverage") if isinstance(document.get("coverage"), Mapping) else None,
        document.get("attribution") if isinstance(document.get("attribution"), Mapping) else None,
    )

    explicit_reference: Mapping[str, Any] | None = None
    if reference_path is not None:
        ref_document = _read_json(Path(reference_path))
        if isinstance(ref_document, Mapping):
            explicit_reference = ref_document
        elif isinstance(ref_document, list):
            explicit_reference = {"reference_distribution": ref_document}
        else:
            raise DefinitionError("reference file must be an object or array")
    reference_payloads = _reference_payloads(document, explicit_reference)
    if explicit_reference is not None:
        document = dict(document)
        document["reference_distribution"] = reference_payloads
    reference_cells = _parse_reference(
        reference_payloads,
        tuple(backbones),
        psa_intervals,
        mw_intervals,
        config,
    )
    return LayerDefinitions(
        schema_version=schema_version,
        backbones=tuple(backbones),
        psa_intervals=psa_intervals,
        mw_intervals=mw_intervals,
        reference_cells=reference_cells,
        config=config,
        source_path=str(definition_path.resolve()),
        raw_document=document,
    )
