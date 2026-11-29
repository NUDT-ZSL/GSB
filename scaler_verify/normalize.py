"""Normalize three declaration schema versions into the unified model.

Schema versions seen in the wild:
  v1 - legacy team A: apiVersion: autoscaling/v1, flat spec, cooldown in
       seconds (converted to ticks via tick_seconds).
  v2 - team B: version: "2", nested replicas/trigger/cooldown/step maps,
       cooldown already in ticks.
  v3 - team C: schema: 3, limits/policy/protection layout.

Every normalized field carries provenance (source version, original field
path, raw value). Validation failures raise DeclarationError carrying
structured FieldError entries; nothing reaches the replay engine then.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .errors import (
    DeclarationError,
    FieldError,
    E_UNKNOWN_VERSION,
    E_MISSING_FIELD,
    E_LIMITS_INVERTED,
    E_INVALID_VALUE,
    E_DUPLICATE_SERVICE,
)
from .model import FieldSource, ScalingPolicy

ROUNDING_RULES = ("ceil", "floor", "round")


def _detect_version(doc: Dict[str, Any]) -> Optional[str]:
    api = doc.get("apiVersion")
    if isinstance(api, str) and api.endswith("/v1"):
        return "v1"
    if doc.get("version") in ("2", 2):
        return "v2"
    if doc.get("schema") in (3, "3"):
        return "v3"
    return None


class _Extractor:
    """Pulls normalized fields out of one document, collecting errors."""

    def __init__(self, fname: str, version: str, tick_seconds: int):
        self.fname = fname
        self.version = version
        self.tick_seconds = tick_seconds
        self.errors: List[FieldError] = []
        self.provenance: Dict[str, FieldSource] = {}

    def error(self, code: str, path: str, message: str, raw: Any = None) -> None:
        self.errors.append(
            FieldError(code=code, file=self.fname, field_path=path,
                       message=message, raw_value=raw)
        )

    def record(self, field: str, path: str, raw: Any) -> None:
        self.provenance[field] = FieldSource(
            source_version=self.version, field_path=path, raw_value=raw
        )

    def require(self, doc: Any, path: str, field: str) -> Any:
        """Walk a dotted path; record provenance or a missing-field error."""
        node = doc
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                self.error(E_MISSING_FIELD, path,
                           f"required field '{path}' is missing")
                return None
            node = node[part]
        self.record(field, path, node)
        return node

    def optional(self, doc: Any, path: str, field: str, default: Any) -> Any:
        node = doc
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                self.record(field, path, default)
                return default
            node = node[part]
        self.record(field, path, node)
        return node

    def as_int(self, path: str, value: Any, minimum: Optional[int] = None
               ) -> Optional[int]:
        if isinstance(value, bool) or not isinstance(value, int):
            self.error(E_INVALID_VALUE, path,
                       f"expected integer, got {value!r}", raw=value)
            return None
        if minimum is not None and value < minimum:
            self.error(E_INVALID_VALUE, path,
                       f"value {value} below minimum {minimum}", raw=value)
            return None
        return value

    def as_number(self, path: str, value: Any,
                  positive: bool = False) -> Optional[float]:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self.error(E_INVALID_VALUE, path,
                       f"expected number, got {value!r}", raw=value)
            return None
        if positive and value <= 0:
            self.error(E_INVALID_VALUE, path,
                       f"value {value} must be positive", raw=value)
            return None
        return float(value)

    def as_rounding(self, path: str, value: Any) -> Optional[str]:
        if value not in ROUNDING_RULES:
            self.error(E_INVALID_VALUE, path,
                       f"rounding must be one of {ROUNDING_RULES}", raw=value)
            return None
        return value


def _extract_v1(doc: Dict[str, Any], ex: _Extractor) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    out["service"] = ex.require(doc, "metadata.name", "service")
    out["namespace"] = ex.optional(doc, "metadata.namespace", "namespace",
                                   "default")
    out["min_replicas"] = ex.as_int(
        "spec.minReplicas", ex.require(doc, "spec.minReplicas",
                                       "min_replicas"), 0)
    out["max_replicas"] = ex.as_int(
        "spec.maxReplicas", ex.require(doc, "spec.maxReplicas",
                                       "max_replicas"), 1)
    out["metric_name"] = ex.require(doc, "spec.metricName", "metric_name")
    out["threshold"] = ex.as_number(
        "spec.targetPerReplica",
        ex.require(doc, "spec.targetPerReplica", "threshold"), positive=True)
    cooldown_seconds = ex.as_int(
        "spec.cooldownSeconds",
        ex.require(doc, "spec.cooldownSeconds", "cooldown"), 0)
    if cooldown_seconds is not None:
        # v1 expresses one cooldown in seconds applied to both directions.
        ticks = -(-cooldown_seconds // ex.tick_seconds)  # ceil division
        out["cooldown_up_ticks"] = ticks
        out["cooldown_down_ticks"] = ticks
    step = ex.as_int("spec.maxStep",
                     ex.optional(doc, "spec.maxStep", "max_step", 1), 1)
    out["max_step_up"] = step
    out["max_step_down"] = step
    out["rounding"] = ex.as_rounding(
        "spec.rounding", ex.optional(doc, "spec.rounding", "rounding", "ceil"))
    protected = ex.optional(doc, "spec.protected", "protected", False)
    out["protected"] = bool(protected)
    out["min_alive"] = ex.as_int(
        "spec.minAlive", ex.optional(doc, "spec.minAlive", "min_alive", 0), 0)
    return out


def _extract_v2(doc: Dict[str, Any], ex: _Extractor) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    out["service"] = ex.require(doc, "service", "service")
    out["namespace"] = ex.optional(doc, "namespace", "namespace", "default")
    out["min_replicas"] = ex.as_int(
        "replicas.min", ex.require(doc, "replicas.min", "min_replicas"), 0)
    out["max_replicas"] = ex.as_int(
        "replicas.max", ex.require(doc, "replicas.max", "max_replicas"), 1)
    out["metric_name"] = ex.require(doc, "trigger.metric", "metric_name")
    out["threshold"] = ex.as_number(
        "trigger.threshold",
        ex.require(doc, "trigger.threshold", "threshold"), positive=True)
    out["cooldown_up_ticks"] = ex.as_int(
        "cooldown.scaleUpTicks",
        ex.optional(doc, "cooldown.scaleUpTicks", "cooldown_up", 0), 0)
    out["cooldown_down_ticks"] = ex.as_int(
        "cooldown.scaleDownTicks",
        ex.optional(doc, "cooldown.scaleDownTicks", "cooldown_down", 0), 0)
    out["max_step_up"] = ex.as_int(
        "step.up", ex.optional(doc, "step.up", "max_step_up", 1), 1)
    out["max_step_down"] = ex.as_int(
        "step.down", ex.optional(doc, "step.down", "max_step_down", 1), 1)
    out["rounding"] = ex.as_rounding(
        "rounding", ex.optional(doc, "rounding", "rounding", "ceil"))
    protected = ex.optional(doc, "protection.inventoryDeduction",
                            "protected", False)
    out["protected"] = bool(protected)
    out["min_alive"] = ex.as_int(
        "protection.minAlive",
        ex.optional(doc, "protection.minAlive", "min_alive", 0), 0)
    return out


def _extract_v3(doc: Dict[str, Any], ex: _Extractor) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    out["service"] = ex.require(doc, "service", "service")
    out["namespace"] = ex.optional(doc, "namespace", "namespace", "default")
    out["min_replicas"] = ex.as_int(
        "limits.lower", ex.require(doc, "limits.lower", "min_replicas"), 0)
    out["max_replicas"] = ex.as_int(
        "limits.upper", ex.require(doc, "limits.upper", "max_replicas"), 1)
    out["metric_name"] = ex.require(doc, "policy.metric", "metric_name")
    out["threshold"] = ex.as_number(
        "policy.targetValue",
        ex.require(doc, "policy.targetValue", "threshold"), positive=True)
    out["cooldown_up_ticks"] = ex.as_int(
        "policy.cooldownWindowTicks.up",
        ex.optional(doc, "policy.cooldownWindowTicks.up", "cooldown_up", 0), 0)
    out["cooldown_down_ticks"] = ex.as_int(
        "policy.cooldownWindowTicks.down",
        ex.optional(doc, "policy.cooldownWindowTicks.down", "cooldown_down",
                    0), 0)
    out["max_step_up"] = ex.as_int(
        "policy.maxDelta.up",
        ex.optional(doc, "policy.maxDelta.up", "max_step_up", 1), 1)
    out["max_step_down"] = ex.as_int(
        "policy.maxDelta.down",
        ex.optional(doc, "policy.maxDelta.down", "max_step_down", 1), 1)
    out["rounding"] = ex.as_rounding(
        "policy.rounding",
        ex.optional(doc, "policy.rounding", "rounding", "ceil"))
    role = ex.optional(doc, "protection.role", "protected", None)
    out["protected"] = role == "inventory-deduction"
    out["min_alive"] = ex.as_int(
        "protection.minAlive",
        ex.optional(doc, "protection.minAlive", "min_alive", 0), 0)
    return out


_EXTRACTORS = {"v1": _extract_v1, "v2": _extract_v2, "v3": _extract_v3}


def normalize_file(path: str, tick_seconds: int = 30) -> ScalingPolicy:
    """Normalize one declaration file into a ScalingPolicy."""
    fname = os.path.basename(path)
    with open(path, "r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict):
        raise DeclarationError([FieldError(
            code=E_INVALID_VALUE, file=fname, field_path="$",
            message="declaration document must be a mapping")])

    version = _detect_version(doc)
    if version is None:
        raise DeclarationError([FieldError(
            code=E_UNKNOWN_VERSION, file=fname, field_path="$",
            message="unrecognized schema version; expected apiVersion "
                    "'*/v1', version '2' or schema 3",
            raw_value={k: doc.get(k) for k in
                       ("apiVersion", "version", "schema") if k in doc})])

    ex = _Extractor(fname, version, tick_seconds)
    fields = _EXTRACTORS[version](doc, ex)

    lo, hi = fields.get("min_replicas"), fields.get("max_replicas")
    if lo is not None and hi is not None and lo > hi:
        ex.error(E_LIMITS_INVERTED, "min_replicas/max_replicas",
                 f"min_replicas {lo} exceeds max_replicas {hi}",
                 raw={"min": lo, "max": hi})
    if fields.get("protected") and not fields.get("min_alive"):
        ex.error(E_MISSING_FIELD, "min_alive",
                 "protected service must declare a positive min_alive",
                 raw=fields.get("min_alive"))
    if (fields.get("protected") and fields.get("min_alive") is not None
            and hi is not None and fields["min_alive"] > hi):
        ex.error(E_INVALID_VALUE, "min_alive",
                 f"min_alive {fields['min_alive']} exceeds max_replicas {hi}",
                 raw=fields.get("min_alive"))
    if ex.errors:
        raise DeclarationError(ex.errors)

    return ScalingPolicy(
        service=fields["service"],
        namespace=fields["namespace"],
        min_replicas=fields["min_replicas"],
        max_replicas=fields["max_replicas"],
        metric_name=fields["metric_name"],
        threshold=fields["threshold"],
        rounding=fields["rounding"],
        cooldown_up_ticks=fields["cooldown_up_ticks"],
        cooldown_down_ticks=fields["cooldown_down_ticks"],
        max_step_up=fields["max_step_up"],
        max_step_down=fields["max_step_down"],
        protected=fields["protected"],
        min_alive=fields["min_alive"],
        source_file=fname,
        schema_version=version,
        provenance=ex.provenance,
    )


def normalize_dir(decl_dir: str, tick_seconds: int = 30
                  ) -> Dict[str, ScalingPolicy]:
    """Normalize every *.yaml declaration in a directory, keyed by service."""
    policies: Dict[str, ScalingPolicy] = {}
    errors: List[FieldError] = []
    for fname in sorted(os.listdir(decl_dir)):
        if not fname.endswith((".yaml", ".yml")):
            continue
        try:
            policy = normalize_file(os.path.join(decl_dir, fname),
                                    tick_seconds)
        except DeclarationError as exc:
            errors.extend(exc.errors)
            continue
        if policy.service in policies:
            errors.append(FieldError(
                code=E_DUPLICATE_SERVICE, file=fname,
                field_path="service",
                message=f"service '{policy.service}' declared twice",
                raw_value=policy.service))
            continue
        policies[policy.service] = policy
    if errors:
        raise DeclarationError(errors)
    return policies
