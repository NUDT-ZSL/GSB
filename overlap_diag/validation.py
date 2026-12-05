from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import BusinessError, ValidationIssue
from .generator import BUCKETS_SCHEMA, EVENTS_SCHEMA
from .util import as_float, as_int, digest, rounded


@dataclass
class NormalizedLayer:
    layer_id: str
    backward_us: float
    grad_elements: int
    start_us: float
    end_us: float


@dataclass
class NormalizedStep:
    number: int
    layers: list[NormalizedLayer]
    compute_end_us: float


@dataclass
class NormalizedBucket:
    bucket_id: int
    layers: list[str]
    capacity_elements: int
    declared_capacity: int | None


@dataclass
class PreparedInputs:
    events: dict[str, Any]
    scheme: dict[str, Any]
    model_layers: list[str]
    total_parameters: int
    steps: list[NormalizedStep]
    buckets: list[NormalizedBucket]
    layer_to_bucket: dict[str, int]
    events_digest: str
    scheme_digest: str
    bucket_ready: dict[int, dict[int, float]] = field(default_factory=dict)

    @property
    def scheme_id(self) -> str:
        return str(self.scheme["scheme_id"])

    def step(self, number: int) -> NormalizedStep:
        for step in self.steps:
            if step.number == number:
                return step
        raise KeyError(number)

    def readiness(self, step_number: int) -> dict[int, float]:
        return self.bucket_ready[step_number]


@dataclass
class ValidationResult:
    ok: bool
    events: dict[str, Any]
    scheme: dict[str, Any]
    prepared: PreparedInputs | None
    issues: list[ValidationIssue]
    partition: list[dict[str, Any]]
    readiness: dict[str, dict[str, float]]

    @property
    def business_code(self) -> int:
        return self.issues[0].business_code if self.issues else 0

    def as_dict(self) -> dict[str, Any]:
        result = {
            "ok": self.ok,
            "business_code": self.business_code,
            "errors": [issue.as_dict() for issue in self.issues],
            "bucket_partition": self.partition,
            "bucket_ready_at_us": self.readiness,
        }
        if self.prepared is not None:
            result["scheme_id"] = self.prepared.scheme_id
            result["model"] = {
                "layers": len(self.prepared.model_layers),
                "total_parameters": self.prepared.total_parameters,
            }
            result["events_digest"] = self.prepared.events_digest
            result["scheme_digest"] = self.prepared.scheme_digest
        return result


def _issue(
    issues: list[ValidationIssue],
    code: str,
    message: str,
    *,
    buckets: list[int] | None = None,
    steps: list[int] | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    issues.append(
        ValidationIssue(
            code=code,
            message=message,
            affected_buckets=sorted(set(buckets or [])),
            affected_steps=sorted(set(steps or [])),
            details=details or {},
        )
    )


def _parse_model(
    events: dict[str, Any], issues: list[ValidationIssue]
) -> tuple[list[str], dict[str, int], int, list[int]]:
    model = events.get("model")
    if not isinstance(model, dict):
        _issue(issues, "E_EVENT_SCHEMA", "events.model must be an object")
        return [], {}, 0, []

    raw_layers = model.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        _issue(issues, "E_EVENT_SCHEMA", "events.model.layers must be a non-empty list")
        return [], {}, 0, []

    layer_ids: list[str] = []
    elements: dict[str, int] = {}
    for index, raw_layer in enumerate(raw_layers):
        if not isinstance(raw_layer, dict):
            _issue(
                issues,
                "E_EVENT_SCHEMA",
                "model layer entries must be objects",
                details={"index": index},
            )
            continue
        layer_id = raw_layer.get("layer_id")
        if not isinstance(layer_id, str) or not layer_id:
            _issue(
                issues,
                "E_EVENT_SCHEMA",
                "model layer_id must be a non-empty string",
                details={"index": index},
            )
            continue
        if layer_id in elements:
            _issue(
                issues,
                "E_EVENT_SCHEMA",
                f"duplicate model layer_id: {layer_id}",
                details={"layer_id": layer_id},
            )
            continue
        try:
            grad_elements = as_int(
                raw_layer.get("grad_elements"), "model.layers.grad_elements"
            )
        except BusinessError as exc:
            issues.append(exc.issue)
            continue
        if grad_elements < 0:
            _issue(
                issues,
                "E_INVALID_NUMBER",
                f"model gradient element count must be non-negative: {layer_id}",
                details={"layer_id": layer_id, "grad_elements": grad_elements},
            )
            continue
        layer_ids.append(layer_id)
        elements[layer_id] = grad_elements

    try:
        total_parameters = as_int(
            model.get("total_parameters"), "model.total_parameters"
        )
    except BusinessError as exc:
        issues.append(exc.issue)
        total_parameters = sum(elements.values()) if elements else 0
    if total_parameters < 0:
        _issue(
            issues,
            "E_INVALID_NUMBER",
            "model.total_parameters must be non-negative",
            details={"total_parameters": total_parameters},
        )
        total_parameters = 0
    return layer_ids, elements, total_parameters, list(elements.values())


def _parse_steps(
    events: dict[str, Any],
    model_layers: list[str],
    model_elements: dict[str, int],
    total_parameters: int,
    issues: list[ValidationIssue],
) -> list[NormalizedStep]:
    raw_steps = events.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        _issue(issues, "E_EVENT_SCHEMA", "events.steps must be a non-empty list")
        return []

    model_set = set(model_layers)
    normalized: list[NormalizedStep] = []
    seen_steps: set[int] = set()
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            _issue(issues, "E_EVENT_SCHEMA", "step entries must be objects")
            continue
        try:
            step_number = as_int(raw_step.get("step"), "steps.step")
        except BusinessError as exc:
            issues.append(exc.issue)
            continue
        if step_number < 1:
            _issue(
                issues,
                "E_INVALID_NUMBER",
                f"step number must be positive: {step_number}",
                steps=[step_number],
            )
            continue
        if step_number in seen_steps:
            _issue(
                issues,
                "E_EVENT_SCHEMA",
                f"duplicate step number: {step_number}",
                steps=[step_number],
            )
            continue
        seen_steps.add(step_number)

        raw_layers = raw_step.get("layers")
        if not isinstance(raw_layers, list) or not raw_layers:
            _issue(
                issues,
                "E_EVENT_SCHEMA",
                f"step {step_number} layers must be a non-empty list",
                steps=[step_number],
            )
            continue

        step_layers: list[NormalizedLayer] = []
        step_layer_ids: set[str] = set()
        step_grad_sum = 0
        step_has_grad = True
        cursor = 0.0
        for index, raw_layer in enumerate(raw_layers):
            if not isinstance(raw_layer, dict):
                _issue(
                    issues,
                    "E_EVENT_SCHEMA",
                    f"step {step_number} layer entry must be an object",
                    steps=[step_number],
                    details={"index": index},
                )
                step_has_grad = False
                continue
            layer_id = raw_layer.get("layer_id")
            if not isinstance(layer_id, str) or not layer_id:
                _issue(
                    issues,
                    "E_EVENT_SCHEMA",
                    f"step {step_number} layer_id must be a non-empty string",
                    steps=[step_number],
                )
                step_has_grad = False
                continue
            if layer_id not in model_set:
                _issue(
                    issues,
                    "E_EVENT_LAYER_SET",
                    f"step {step_number} contains unknown model layer: {layer_id}",
                    steps=[step_number],
                    details={"layer_id": layer_id},
                )
                step_has_grad = False
                continue
            if layer_id in step_layer_ids:
                _issue(
                    issues,
                    "E_EVENT_LAYER_SET",
                    f"step {step_number} contains duplicate layer: {layer_id}",
                    steps=[step_number],
                    details={"layer_id": layer_id},
                )
                step_has_grad = False
                continue
            step_layer_ids.add(layer_id)
            try:
                backward_us = as_float(
                    raw_layer.get("backward_us"),
                    f"steps[{step_number}].layers.backward_us",
                    step=step_number,
                )
            except BusinessError as exc:
                issues.append(exc.issue)
                step_has_grad = False
                continue
            if backward_us < 0:
                _issue(
                    issues,
                    "E_INVALID_NUMBER",
                    f"step {step_number} backward_us must be non-negative for {layer_id}",
                    steps=[step_number],
                    details={"layer_id": layer_id, "backward_us": backward_us},
                )
                step_has_grad = False
                continue

            if "grad_elements" not in raw_layer or raw_layer.get("grad_elements") is None:
                _issue(
                    issues,
                    "E_GRAD_MISSING",
                    f"step {step_number} layer {layer_id} is missing grad_elements",
                    steps=[step_number],
                    details={"layer_id": layer_id},
                )
                grad_elements = model_elements.get(layer_id, 0)
                step_has_grad = False
            else:
                try:
                    grad_elements = as_int(
                        raw_layer.get("grad_elements"),
                        f"steps[{step_number}].layers.grad_elements",
                        step=step_number,
                    )
                except BusinessError as exc:
                    issues.append(exc.issue)
                    grad_elements = model_elements.get(layer_id, 0)
                    step_has_grad = False
                if grad_elements < 0:
                    _issue(
                        issues,
                        "E_INVALID_NUMBER",
                        f"step {step_number} grad_elements must be non-negative for {layer_id}",
                        steps=[step_number],
                        details={"layer_id": layer_id, "grad_elements": grad_elements},
                    )
                    step_has_grad = False

            end = cursor + backward_us
            step_layers.append(
                NormalizedLayer(
                    layer_id=layer_id,
                    backward_us=backward_us,
                    grad_elements=grad_elements,
                    start_us=cursor,
                    end_us=end,
                )
            )
            step_grad_sum += grad_elements
            cursor = end

        missing_layers = sorted(model_set - step_layer_ids)
        extra_order = len(step_layers) != len(model_set)
        if missing_layers:
            _issue(
                issues,
                "E_EVENT_LAYER_SET",
                f"step {step_number} does not contain all model layers",
                steps=[step_number],
                details={"missing_layers": missing_layers},
            )
        elif extra_order:
            _issue(
                issues,
                "E_EVENT_LAYER_SET",
                f"step {step_number} layer set does not match model",
                steps=[step_number],
            )

        if step_has_grad and step_grad_sum != total_parameters:
            _issue(
                issues,
                "E_BUCKET_SIZE_MISMATCH",
                (
                    f"step {step_number} gradient elements total {step_grad_sum} "
                    f"does not equal model.total_parameters {total_parameters}"
                ),
                steps=[step_number],
                details={
                    "actual_elements": step_grad_sum,
                    "expected_elements": total_parameters,
                },
            )
        elif step_has_grad:
            for layer_id, expected in model_elements.items():
                actual = next(
                    (
                        layer.grad_elements
                        for layer in step_layers
                        if layer.layer_id == layer_id
                    ),
                    None,
                )
                if actual is not None and actual != expected:
                    _issue(
                        issues,
                        "E_BUCKET_SIZE_MISMATCH",
                        (
                            f"step {step_number} layer {layer_id} gradient elements "
                            f"{actual} differ from model declaration {expected}"
                        ),
                        steps=[step_number],
                        details={
                            "layer_id": layer_id,
                            "actual_elements": actual,
                            "expected_elements": expected,
                        },
                    )

        normalized.append(
            NormalizedStep(
                number=step_number,
                layers=step_layers,
                compute_end_us=cursor,
            )
        )
    normalized.sort(key=lambda step: step.number)
    return normalized


def _parse_scheme(
    scheme: dict[str, Any],
    model_layers: list[str],
    normalized_steps: list[NormalizedStep],
    total_parameters: int,
    issues: list[ValidationIssue],
) -> tuple[list[NormalizedBucket], dict[str, int]]:
    raw_buckets = scheme.get("buckets")
    if not isinstance(raw_buckets, list) or not raw_buckets:
        _issue(issues, "E_SCHEME", "scheme.buckets must be a non-empty list")
        return [], {}

    parsed: list[NormalizedBucket] = []
    layer_owner: dict[str, int] = {}
    seen_bucket_ids: set[int] = set()
    all_steps = [step.number for step in normalized_steps]
    for index, raw_bucket in enumerate(raw_buckets):
        if not isinstance(raw_bucket, dict):
            _issue(issues, "E_SCHEME", "bucket entries must be objects")
            continue
        try:
            bucket_id = as_int(raw_bucket.get("bucket_id"), "buckets.bucket_id")
        except BusinessError as exc:
            issues.append(exc.issue)
            continue
        if bucket_id in seen_bucket_ids:
            _issue(
                issues,
                "E_BUCKET_ID_GAP",
                f"duplicate bucket_id: {bucket_id}",
                buckets=[bucket_id],
            )
            continue
        seen_bucket_ids.add(bucket_id)

        raw_layers = raw_bucket.get("layers")
        if not isinstance(raw_layers, list) or not raw_layers:
            _issue(
                issues,
                "E_BUCKET_COVERAGE",
                f"bucket {bucket_id} must contain at least one layer",
                buckets=[bucket_id],
                steps=all_steps,
            )
            continue
        bucket_layers: list[str] = []
        for layer_id in raw_layers:
            if not isinstance(layer_id, str) or not layer_id:
                _issue(
                    issues,
                    "E_SCHEME",
                    f"bucket {bucket_id} layer ids must be non-empty strings",
                    buckets=[bucket_id],
                    steps=all_steps,
                )
                continue
            if layer_id not in set(model_layers):
                _issue(
                    issues,
                    "E_BUCKET_UNKNOWN_LAYER",
                    f"bucket {bucket_id} contains unknown layer: {layer_id}",
                    buckets=[bucket_id],
                    steps=all_steps,
                    details={"layer_id": layer_id},
                )
                continue
            if layer_id in bucket_layers:
                _issue(
                    issues,
                    "E_BUCKET_OVERLAP",
                    f"bucket {bucket_id} repeats layer: {layer_id}",
                    buckets=[bucket_id],
                    steps=all_steps,
                    details={"layer_id": layer_id},
                )
                continue
            if layer_id in layer_owner:
                _issue(
                    issues,
                    "E_BUCKET_OVERLAP",
                    (
                        f"layer {layer_id} occurs in buckets "
                        f"{layer_owner[layer_id]} and {bucket_id}"
                    ),
                    buckets=[layer_owner[layer_id], bucket_id],
                    steps=all_steps,
                    details={"layer_id": layer_id},
                )
                continue
            layer_owner[layer_id] = bucket_id
            bucket_layers.append(layer_id)

        declared_capacity = None
        if "capacity_elements" in raw_bucket:
            try:
                declared_capacity = as_int(
                    raw_bucket.get("capacity_elements"),
                    f"buckets[{bucket_id}].capacity_elements",
                )
            except BusinessError as exc:
                issues.append(exc.issue)
            if declared_capacity is not None and declared_capacity < 0:
                _issue(
                    issues,
                    "E_INVALID_NUMBER",
                    f"bucket {bucket_id} capacity_elements must be non-negative",
                    buckets=[bucket_id],
                    steps=all_steps,
                )

        normalized_bucket = NormalizedBucket(
            bucket_id=bucket_id,
            layers=bucket_layers,
            capacity_elements=0,
            declared_capacity=declared_capacity,
        )
        for step in normalized_steps:
            step_layer_map = {layer.layer_id: layer for layer in step.layers}
            if all(layer_id in step_layer_map for layer_id in bucket_layers):
                normalized_bucket.capacity_elements = sum(
                    step_layer_map[layer_id].grad_elements for layer_id in bucket_layers
                )
                break
        parsed.append(normalized_bucket)

    expected_ids = set(range(1, max(seen_bucket_ids, default=0) + 1))
    missing_ids = sorted(expected_ids - seen_bucket_ids)
    if missing_ids:
        _issue(
            issues,
            "E_BUCKET_ID_GAP",
            f"bucket ids must start at 1 and be contiguous; missing: {missing_ids}",
            buckets=missing_ids,
            steps=all_steps,
            details={"missing_bucket_ids": missing_ids},
        )
    if seen_bucket_ids and min(seen_bucket_ids) != 1:
        _issue(
            issues,
            "E_BUCKET_ID_GAP",
            f"bucket ids must start at 1; first id is {min(seen_bucket_ids)}",
            buckets=[min(seen_bucket_ids)],
            steps=all_steps,
        )

    model_set = set(model_layers)
    covered = set(layer_owner)
    missing_layers = sorted(model_set - covered)
    if missing_layers:
        _issue(
            issues,
            "E_BUCKET_COVERAGE",
            "bucket union does not cover every model layer",
            buckets=[bucket.bucket_id for bucket in parsed],
            steps=all_steps,
            details={"missing_layers": missing_layers},
        )
    unknown_layers = sorted(covered - model_set)
    if unknown_layers:
        # Unknown layers are reported above with their bucket; this keeps the
        # aggregate error visible even if the per-bucket issue was skipped.
        _issue(
            issues,
            "E_BUCKET_UNKNOWN_LAYER",
            "bucket union contains unknown layers",
            steps=all_steps,
            details={"unknown_layers": unknown_layers},
        )

    for bucket in parsed:
        if bucket.declared_capacity is None:
            continue
        mismatch_steps = []
        actual_values = []
        for step in normalized_steps:
            layer_map = {layer.layer_id: layer for layer in step.layers}
            if not all(layer_id in layer_map for layer_id in bucket.layers):
                continue
            actual = sum(
                layer_map[layer_id].grad_elements for layer_id in bucket.layers
            )
            if actual != bucket.declared_capacity:
                mismatch_steps.append(step.number)
                actual_values.append(actual)
        if mismatch_steps:
            _issue(
                issues,
                "E_BUCKET_SIZE_MISMATCH",
                (
                    f"bucket {bucket.bucket_id} declares "
                    f"{bucket.declared_capacity} elements but the event steps "
                    f"contain {actual_values[0]}"
                ),
                buckets=[bucket.bucket_id],
                steps=mismatch_steps,
                details={
                    "bucket_id": bucket.bucket_id,
                    "actual_elements": actual_values[0],
                    "step_actual_elements": {
                        str(step): actual
                        for step, actual in zip(mismatch_steps, actual_values)
                    },
                    "expected_elements": bucket.declared_capacity,
                },
            )

    bucket_sum = sum(bucket.capacity_elements for bucket in parsed)
    if parsed and normalized_steps and bucket_sum != total_parameters:
        _issue(
            issues,
            "E_BUCKET_SIZE_MISMATCH",
            (
                f"sum of bucket gradient elements {bucket_sum} does not equal "
                f"model.total_parameters {total_parameters}"
            ),
            buckets=[bucket.bucket_id for bucket in parsed],
            steps=[step.number for step in normalized_steps],
            details={
                "actual_elements": bucket_sum,
                "expected_elements": total_parameters,
            },
        )
    return sorted(parsed, key=lambda bucket: bucket.bucket_id), layer_owner


def _build_partition(
    buckets: list[NormalizedBucket], steps: list[NormalizedStep]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, float]]]:
    partition = []
    readiness: dict[str, dict[str, float]] = {}
    for bucket in buckets:
        row = {
            "bucket_id": bucket.bucket_id,
            "layers": bucket.layers,
            "grad_elements": bucket.capacity_elements,
            "declared_capacity_elements": bucket.declared_capacity,
        }
        partition.append(row)
        for step in steps:
            layer_map = {layer.layer_id: layer for layer in step.layers}
            known = [layer_id for layer_id in bucket.layers if layer_id in layer_map]
            if not known:
                continue
            ready = max(layer_map[layer_id].end_us for layer_id in known)
            readiness.setdefault(str(step.number), {})[
                str(bucket.bucket_id)
            ] = rounded(ready)
    return partition, readiness


def validate_inputs(events: dict[str, Any], scheme: dict[str, Any]) -> ValidationResult:
    issues: list[ValidationIssue] = []
    if not isinstance(events, dict):
        _issue(issues, "E_EVENT_SCHEMA", "event document must be an object")
        events = {}
    if not isinstance(scheme, dict):
        _issue(issues, "E_SCHEME", "bucket scheme must be an object")
        scheme = {}

    if events.get("schema") != EVENTS_SCHEMA:
        _issue(
            issues,
            "E_EVENT_SCHEMA",
            f"event schema must be {EVENTS_SCHEMA}",
            details={"actual": events.get("schema")},
        )
    if scheme.get("schema") != BUCKETS_SCHEMA:
        _issue(
            issues,
            "E_SCHEME",
            f"bucket schema must be {BUCKETS_SCHEMA}",
            details={"actual": scheme.get("schema")},
        )
    if not isinstance(scheme.get("scheme_id"), str) or not scheme.get("scheme_id"):
        _issue(issues, "E_SCHEME", "scheme_id must be a non-empty string")

    model_layers, model_elements, total_parameters, _ = _parse_model(events, issues)
    steps = _parse_steps(
        events, model_layers, model_elements, total_parameters, issues
    )
    buckets, layer_owner = _parse_scheme(
        scheme, model_layers, steps, total_parameters, issues
    )
    partition, readiness = _build_partition(buckets, steps)

    # Once bucket ownership is known, enrich missing-gradient errors with the
    # bucket id so the caller can identify the exact partition member.
    for issue in issues:
        if issue.code != "E_GRAD_MISSING":
            continue
        layer_id = issue.details.get("layer_id")
        if layer_id in layer_owner:
            issue.affected_buckets = sorted(
                set(issue.affected_buckets) | {layer_owner[layer_id]}
            )

    prepared = None
    if not issues:
        bucket_ready: dict[int, dict[int, float]] = {}
        for step in steps:
            layer_map = {layer.layer_id: layer for layer in step.layers}
            bucket_ready[step.number] = {}
            for bucket in buckets:
                bucket_ready[step.number][bucket.bucket_id] = max(
                    layer_map[layer_id].end_us for layer_id in bucket.layers
                )
        prepared = PreparedInputs(
            events=events,
            scheme=scheme,
            model_layers=model_layers,
            total_parameters=total_parameters,
            steps=steps,
            buckets=buckets,
            layer_to_bucket=layer_owner,
            events_digest=digest(events),
            scheme_digest=digest(scheme),
            bucket_ready=bucket_ready,
        )

    return ValidationResult(
        ok=not issues,
        events=events,
        scheme=scheme,
        prepared=prepared,
        issues=issues,
        partition=partition,
        readiness=readiness,
    )


def require_prepared(events: dict[str, Any], scheme: dict[str, Any]) -> PreparedInputs:
    result = validate_inputs(events, scheme)
    if not result.ok or result.prepared is None:
        raise BusinessError(
            result.issues[0].code,
            result.issues[0].message,
            affected_buckets=result.issues[0].affected_buckets,
            affected_steps=result.issues[0].affected_steps,
            details={
                "validation": result.as_dict(),
                "all_issues": [issue.as_dict() for issue in result.issues],
            },
        )
    return result.prepared

