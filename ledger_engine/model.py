"""Input schema, normalization, and validation for the ledger engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping


UTC = timezone.utc
HAZARD_TYPES = ("damaged", "missing", "settled")
FACILITY_STATUSES = ("normal", "damaged", "missing", "settled")
RESOLUTION_RESULTS = frozenset(
    {"repaired", "replaced", "restored", "resolved", "normal", "false_alarm"}
)
NON_RESOLUTION_RESULTS = frozenset({"unresolved", "monitoring", "temporary", "pending"})

REASON_FACILITY_ID_MISSING = "FACILITY_ID_MISSING"
REASON_FACILITY_NOT_FOUND = "FACILITY_NOT_FOUND"
REASON_GRID_MISMATCH = "GRID_MISMATCH"
REASON_FACILITY_GRID_UNKNOWN = "FACILITY_GRID_UNKNOWN"


class ValidationError(ValueError):
    """Raised when the input ledger cannot be interpreted safely."""


def parse_timestamp(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty ISO-8601 timestamp")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"{field_name} is not a valid ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValidationError(f"{field_name} must include a timezone: {value!r}")
    return parsed.astimezone(UTC)


def format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _text(value: Any, field_name: str, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise ValidationError(f"{field_name} is required")
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string")
    value = value.strip()
    if not value:
        if required:
            raise ValidationError(f"{field_name} must not be empty")
        return None
    return value


def _integer(value: Any, field_name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field_name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValidationError(f"{field_name} must be >= {minimum}")
    return value


def _number(value: Any, field_name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{field_name} must be a number")
    number = float(value)
    if positive and number <= 0:
        raise ValidationError(f"{field_name} must be > 0")
    if number != number or number in (float("inf"), float("-inf")):
        raise ValidationError(f"{field_name} must be finite")
    return number


def _ensure_unique(records: Iterable[Any], key: str, collection_name: str) -> None:
    seen: set[str] = set()
    for record in records:
        identifier = getattr(record, key)
        if identifier in seen:
            raise ValidationError(f"duplicate {key} {identifier!r} in {collection_name}")
        seen.add(identifier)


@dataclass(frozen=True)
class RoadGrid:
    grid_id: str
    district_id: str
    district_name: str
    grid_name: str
    historical_hazard_count: int


@dataclass(frozen=True)
class Facility:
    facility_id: str
    facility_name: str
    facility_type: str
    grid_id: str
    initial_status: str


@dataclass(frozen=True)
class InspectionReport:
    report_id: str
    facility_id: str | None
    reported_grid_id: str | None
    hazard_type: str
    severity: int
    reported_at: datetime
    inspector_id: str


@dataclass(frozen=True)
class Dispatch:
    dispatch_id: str
    source_record_id: str
    report_id: str | None
    grid_id: str | None
    team_id: str
    team_name: str
    dispatched_at: datetime


@dataclass(frozen=True)
class Disposal:
    disposal_id: str
    source_record_id: str
    dispatch_id: str | None
    grid_id: str | None
    completed_at: datetime
    result: str
    team_id: str | None
    team_name: str | None


@dataclass(frozen=True)
class Policy:
    settlement_at: datetime
    sla_hours_by_severity: Mapping[int, float]
    report_weight: int = 3
    severity_weight: int = 2
    history_weight: int = 1

    def sla_hours(self, severity: int) -> float:
        try:
            return self.sla_hours_by_severity[severity]
        except KeyError as exc:
            raise ValidationError(f"no SLA rule for severity {severity}") from exc

    def due_at(self, start: datetime, severity: int) -> datetime:
        return start + timedelta(hours=self.sla_hours(severity))


@dataclass(frozen=True)
class LedgerData:
    grids: tuple[RoadGrid, ...]
    facilities: tuple[Facility, ...]
    reports: tuple[InspectionReport, ...]
    dispatches: tuple[Dispatch, ...]
    disposals: tuple[Disposal, ...]
    policy: Policy
    grid_by_id: Mapping[str, RoadGrid] = field(init=False, repr=False)
    facility_by_id: Mapping[str, Facility] = field(init=False, repr=False)
    report_by_id: Mapping[str, InspectionReport] = field(init=False, repr=False)
    dispatch_by_id: Mapping[str, Dispatch] = field(init=False, repr=False)
    disposal_by_id: Mapping[str, Disposal] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "grid_by_id", {row.grid_id: row for row in self.grids})
        object.__setattr__(
            self, "facility_by_id", {row.facility_id: row for row in self.facilities}
        )
        object.__setattr__(self, "report_by_id", {row.report_id: row for row in self.reports})
        object.__setattr__(
            self, "dispatch_by_id", {row.dispatch_id: row for row in self.dispatches}
        )
        object.__setattr__(
            self, "disposal_by_id", {row.disposal_id: row for row in self.disposals}
        )


def _parse_grid(raw: Mapping[str, Any], index: int) -> RoadGrid:
    prefix = f"road_grids[{index}]"
    return RoadGrid(
        grid_id=_text(raw.get("grid_id"), f"{prefix}.grid_id") or "",
        district_id=_text(raw.get("district_id"), f"{prefix}.district_id") or "",
        district_name=_text(raw.get("district_name"), f"{prefix}.district_name") or "",
        grid_name=_text(raw.get("grid_name"), f"{prefix}.grid_name") or "",
        historical_hazard_count=_integer(
            raw.get("historical_hazard_count", 0),
            f"{prefix}.historical_hazard_count",
            minimum=0,
        ),
    )


def _parse_facility(raw: Mapping[str, Any], index: int) -> Facility:
    prefix = f"facilities[{index}]"
    initial_status = _text(raw.get("initial_status", "normal"), f"{prefix}.initial_status")
    if initial_status not in FACILITY_STATUSES:
        raise ValidationError(
            f"{prefix}.initial_status must be one of {', '.join(FACILITY_STATUSES)}"
        )
    return Facility(
        facility_id=_text(raw.get("facility_id"), f"{prefix}.facility_id") or "",
        facility_name=_text(raw.get("facility_name"), f"{prefix}.facility_name") or "",
        facility_type=_text(raw.get("facility_type"), f"{prefix}.facility_type") or "",
        grid_id=_text(raw.get("grid_id"), f"{prefix}.grid_id") or "",
        initial_status=initial_status,
    )


def _parse_report(raw: Mapping[str, Any], index: int) -> InspectionReport:
    prefix = f"reports[{index}]"
    hazard_type = _text(raw.get("hazard_type"), f"{prefix}.hazard_type")
    if hazard_type not in HAZARD_TYPES:
        raise ValidationError(f"{prefix}.hazard_type must be one of {', '.join(HAZARD_TYPES)}")
    severity = _integer(raw.get("severity"), f"{prefix}.severity", minimum=1)
    if severity > 4:
        raise ValidationError(f"{prefix}.severity must be between 1 and 4")
    return InspectionReport(
        report_id=_text(raw.get("report_id"), f"{prefix}.report_id") or "",
        facility_id=_text(raw.get("facility_id"), f"{prefix}.facility_id", required=False),
        reported_grid_id=_text(
            raw.get("reported_grid_id"), f"{prefix}.reported_grid_id", required=False
        ),
        hazard_type=hazard_type,
        severity=severity,
        reported_at=parse_timestamp(raw.get("reported_at"), f"{prefix}.reported_at"),
        inspector_id=_text(
            raw.get("inspector_id", "unknown"), f"{prefix}.inspector_id", required=False
        )
        or "unknown",
    )


def _parse_dispatch(raw: Mapping[str, Any], index: int) -> Dispatch:
    prefix = f"dispatches[{index}]"
    return Dispatch(
        dispatch_id=_text(raw.get("dispatch_id"), f"{prefix}.dispatch_id") or "",
        source_record_id=_text(
            raw.get("source_record_id", raw.get("dispatch_id")),
            f"{prefix}.source_record_id",
        )
        or "",
        report_id=_text(raw.get("report_id"), f"{prefix}.report_id", required=False),
        grid_id=_text(raw.get("grid_id"), f"{prefix}.grid_id", required=False),
        team_id=_text(raw.get("team_id", "UNASSIGNED"), f"{prefix}.team_id") or "UNASSIGNED",
        team_name=_text(raw.get("team_name", "未指派班组"), f"{prefix}.team_name")
        or "未指派班组",
        dispatched_at=parse_timestamp(raw.get("dispatched_at"), f"{prefix}.dispatched_at"),
    )


def _parse_disposal(raw: Mapping[str, Any], index: int) -> Disposal:
    prefix = f"disposals[{index}]"
    result = _text(raw.get("result"), f"{prefix}.result")
    if result not in RESOLUTION_RESULTS and result not in NON_RESOLUTION_RESULTS:
        raise ValidationError(
            f"{prefix}.result must be a recognized resolution or non-resolution result"
        )
    return Disposal(
        disposal_id=_text(raw.get("disposal_id"), f"{prefix}.disposal_id") or "",
        source_record_id=_text(
            raw.get("source_record_id", raw.get("disposal_id")),
            f"{prefix}.source_record_id",
        )
        or "",
        dispatch_id=_text(raw.get("dispatch_id"), f"{prefix}.dispatch_id", required=False),
        grid_id=_text(raw.get("grid_id"), f"{prefix}.grid_id", required=False),
        completed_at=parse_timestamp(raw.get("completed_at"), f"{prefix}.completed_at"),
        result=result,
        team_id=_text(raw.get("team_id"), f"{prefix}.team_id", required=False),
        team_name=_text(raw.get("team_name"), f"{prefix}.team_name", required=False),
    )


def _parse_policy(raw: Mapping[str, Any]) -> Policy:
    if not isinstance(raw, Mapping):
        raise ValidationError("policy must be an object")
    settlement_at = parse_timestamp(raw.get("settlement_at"), "policy.settlement_at")
    sla_raw = raw.get("sla_hours_by_severity")
    if not isinstance(sla_raw, Mapping):
        raise ValidationError("policy.sla_hours_by_severity must be an object")
    sla: dict[int, float] = {}
    for severity in range(1, 5):
        if str(severity) not in sla_raw and severity not in sla_raw:
            raise ValidationError(f"policy.sla_hours_by_severity missing severity {severity}")
        key: int | str = str(severity) if str(severity) in sla_raw else severity
        sla[severity] = _number(
            sla_raw[key], f"policy.sla_hours_by_severity.{severity}", positive=True
        )
    weights_raw = raw.get("high_incidence_weights", {})
    if not isinstance(weights_raw, Mapping):
        raise ValidationError("policy.high_incidence_weights must be an object")
    return Policy(
        settlement_at=settlement_at,
        sla_hours_by_severity=sla,
        report_weight=_integer(
            weights_raw.get("report_count", weights_raw.get("report", 3)),
            "policy.high_incidence_weights.report_count",
            minimum=0,
        ),
        severity_weight=_integer(
            weights_raw.get("severity_score", weights_raw.get("severity", 2)),
            "policy.high_incidence_weights.severity_score",
            minimum=0,
        ),
        history_weight=_integer(
            weights_raw.get("historical_hazard_count", weights_raw.get("history", 1)),
            "policy.high_incidence_weights.historical_hazard_count",
            minimum=0,
        ),
    )


def parse_ledger(raw: Mapping[str, Any]) -> LedgerData:
    """Validate normalized JSON data and return typed ledger collections."""

    required_collections = ("road_grids", "facilities", "reports", "policy")
    for collection in required_collections:
        if collection not in raw:
            raise ValidationError(f"missing top-level collection {collection!r}")

    def records(name: str) -> list[Mapping[str, Any]]:
        value = raw.get(name, [])
        if not isinstance(value, list):
            raise ValidationError(f"{name} must be a list")
        if any(not isinstance(item, Mapping) for item in value):
            raise ValidationError(f"{name} entries must be objects")
        return list(value)

    grids = tuple(_parse_grid(item, i) for i, item in enumerate(records("road_grids")))
    facilities = tuple(_parse_facility(item, i) for i, item in enumerate(records("facilities")))
    reports = tuple(_parse_report(item, i) for i, item in enumerate(records("reports")))
    dispatches = tuple(_parse_dispatch(item, i) for i, item in enumerate(records("dispatches")))
    disposals = tuple(_parse_disposal(item, i) for i, item in enumerate(records("disposals")))
    policy = _parse_policy(raw["policy"])

    _ensure_unique(grids, "grid_id", "road_grids")
    _ensure_unique(facilities, "facility_id", "facilities")
    _ensure_unique(reports, "report_id", "reports")
    _ensure_unique(dispatches, "dispatch_id", "dispatches")
    _ensure_unique(disposals, "disposal_id", "disposals")

    return LedgerData(
        grids=grids,
        facilities=facilities,
        reports=reports,
        dispatches=dispatches,
        disposals=disposals,
        policy=policy,
    )
