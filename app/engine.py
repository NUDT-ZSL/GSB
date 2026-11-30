from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.hashing import assign_arm, canonical_json, canonical_stratum
from app.statistics import (
    CRITICAL_METRICS,
    METRIC_SPECS,
    MetricSpec,
    cumulative_alpha_spent,
    effect_and_interval,
    normalize_metric_name,
    stable_number,
)


DEFAULT_STATE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "state.json"
)


class BusinessError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        field: str | None = None,
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field
        self.status_code = status_code

    def as_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "field": self.field,
            }
        }


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_utc_iso(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def parse_timestamp(value: Any, *, field: str) -> datetime:
    if isinstance(value, bool) or value is None:
        raise BusinessError(
            "E_INVALID_TIMESTAMP",
            f"{field} must be an ISO-8601 timestamp or Unix epoch seconds",
            field=field,
        )
    if isinstance(value, (int, float)):
        numeric = float(value)
        if not math.isfinite(numeric):
            raise BusinessError(
                "E_INVALID_TIMESTAMP", f"{field} is not finite", field=field
            )
        if abs(numeric) > 100_000_000_000:
            numeric /= 1000.0
        try:
            return datetime.fromtimestamp(numeric, tz=timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise BusinessError(
                "E_INVALID_TIMESTAMP",
                f"{field} cannot be parsed: {exc}",
                field=field,
            ) from exc
    if not isinstance(value, str) or not value.strip():
        raise BusinessError(
            "E_INVALID_TIMESTAMP",
            f"{field} must be a non-empty ISO-8601 timestamp",
            field=field,
        )

    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise BusinessError(
            "E_INVALID_TIMESTAMP",
            f"{field} cannot be parsed as ISO-8601: {value}",
            field=field,
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _first(payload: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return None


STATION_ALIASES = (
    "station_id",
    "station",
    "station_no",
    "station_code",
    "site_id",
    "site",
    "plant_id",
    "pump_station_id",
    "泵站",
    "站点",
    "站点编号",
)
SHIFT_ALIASES = (
    "shift_id",
    "shift",
    "shift_code",
    "team_id",
    "team",
    "crew_id",
    "crew",
    "班组",
    "班次",
    "班组编号",
)


def classify_stratum_key(key: str) -> str | None:
    normalized = key.strip().casefold()
    if normalized in {alias.casefold() for alias in STATION_ALIASES}:
        return "station_id"
    if normalized in {alias.casefold() for alias in SHIFT_ALIASES}:
        return "shift_id"
    if any(token in normalized for token in ("station", "site", "plant", "泵站", "站点")):
        return "station_id"
    if any(token in normalized for token in ("shift", "team", "crew", "班组", "班次")):
        return "shift_id"
    return None


def _stratum_from_record(
    record: Mapping[str, Any], keys: Sequence[str]
) -> dict[str, str]:
    containers: list[Mapping[str, Any]] = [record]
    for container_name in ("stratum", "stratifiers", "layers", "keys", "dimensions"):
        candidate = record.get(container_name)
        if isinstance(candidate, Mapping):
            containers.append(candidate)

    result: dict[str, str] = {}
    for key in keys:
        category = classify_stratum_key(key)
        aliases = (
            STATION_ALIASES
            if category == "station_id"
            else SHIFT_ALIASES
            if category == "shift_id"
            else (key,)
        )
        found: Any = None
        found_field = key
        for container in containers:
            for candidate in (key, *aliases):
                if candidate in container and container[candidate] not in (None, ""):
                    found = container[candidate]
                    found_field = candidate
                    break
            if found is not None:
                break
        if found is None:
            raise BusinessError(
                "E_MISSING_STRATUM_KEY",
                f"missing required stratification key '{key}'",
                field=found_field,
            )
        if isinstance(found, (dict, list, tuple, set)):
            raise BusinessError(
                "E_INVALID_STRATUM_KEY",
                f"stratification key '{key}' must be a scalar value",
                field=found_field,
            )
        result[key] = str(found).strip()
        if not result[key]:
            raise BusinessError(
                "E_MISSING_STRATUM_KEY",
                f"missing required stratification key '{key}'",
                field=found_field,
            )
    return result


def _record_stratum(
    record: Mapping[str, Any], keys: Sequence[str]
) -> tuple[dict[str, str], str, str, str]:
    stratum = _stratum_from_record(record, keys)
    station_value = None
    shift_value = None
    for key, value in stratum.items():
        category = classify_stratum_key(key)
        if category == "station_id":
            station_value = value
        elif category == "shift_id":
            shift_value = value
    if station_value is None or shift_value is None:
        raise BusinessError(
            "E_MISSING_STRATUM_KEY",
            "experiment stratification must identify both station_id and shift_id",
        )
    return stratum, canonical_stratum(stratum, keys), station_value, shift_value


def _normalize_ratio(
    value: float,
    field: str,
    default: float,
    *,
    allow_zero: bool = False,
) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise BusinessError("E_INVALID_CONFIG", f"{field} must be numeric", field=field)
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_CONFIG", f"{field} must be numeric", field=field
        ) from exc
    if 1.0 < numeric <= 100.0:
        numeric /= 100.0
    lower_ok = numeric >= 0.0 if allow_zero else numeric > 0.0
    upper_ok = numeric <= 1.0 if allow_zero else numeric < 1.0
    if not lower_ok or not upper_ok:
        raise BusinessError(
            "E_INVALID_CONFIG",
            f"{field} must be between {0 if allow_zero else '0 (exclusive)'} and 1 "
            "(or a percentage between 0 and 100)",
            field=field,
        )
    return stable_number(numeric, 12)


def _normalize_spending_function(value: Any) -> str:
    if value is None:
        return "obrien_fleming"
    if not isinstance(value, str):
        raise BusinessError(
            "E_INVALID_CONFIG",
            "sequential.spending_function must be a string",
            field="spending_function",
        )
    normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
    accepted = {
        "obrien_fleming",
        "obf",
        "lan_demets_obrien_fleming",
        "pocock",
        "lan_demets_pocock",
        "linear",
        "linear_alpha",
        "constant",
        "none",
        "fixed",
    }
    if normalized not in accepted:
        raise BusinessError(
            "E_INVALID_CONFIG",
            f"unsupported spending function '{value}'",
            field="spending_function",
        )
    return normalized


def _normalize_ranges(payload: Any) -> dict[str, dict[str, float | None]]:
    ranges: dict[str, dict[str, float | None]] = {}
    for spec in METRIC_SPECS:
        ranges[spec.key] = {
            "min": spec.default_minimum,
            "max": spec.default_maximum,
        }

    if payload is None:
        return ranges
    if not isinstance(payload, Mapping):
        raise BusinessError(
            "E_INVALID_CONFIG", "metric_ranges must be an object", field="metric_ranges"
        )

    for raw_name, raw_range in payload.items():
        spec = normalize_metric_name(raw_name)
        if spec is None:
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"unknown metric in metric_ranges: {raw_name}",
                field="metric_ranges",
            )
        if isinstance(raw_range, Mapping):
            minimum = raw_range.get("min")
            maximum = raw_range.get("max")
        elif isinstance(raw_range, (list, tuple)) and len(raw_range) == 2:
            minimum, maximum = raw_range
        else:
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"metric_ranges.{raw_name} must be [min,max] or an object",
                field="metric_ranges",
            )
        try:
            minimum_value = None if minimum is None else float(minimum)
            maximum_value = None if maximum is None else float(maximum)
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"metric_ranges.{raw_name} contains a non-numeric bound",
                field="metric_ranges",
            ) from exc
        if (
            minimum_value is not None
            and maximum_value is not None
            and minimum_value > maximum_value
        ):
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"metric_ranges.{raw_name} minimum exceeds maximum",
                field="metric_ranges",
            )
        ranges[spec.key] = {"min": minimum_value, "max": maximum_value}
    return ranges


def normalize_config(
    payload: Mapping[str, Any],
    *,
    defaults: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if "config" in payload and isinstance(payload["config"], Mapping):
        payload = payload["config"]
    defaults = defaults or {}

    name = _first(payload, "experiment_name", "name", "experiment", "experiment_id")
    if not isinstance(name, str) or not name.strip():
        raise BusinessError(
            "E_INVALID_CONFIG",
            "experiment_name is required",
            field="experiment_name",
        )
    name = name.strip()

    control = _first(
        payload,
        "control_strategy",
        "control_arm",
        "control_group",
        "策略A",
        "对照策略",
    )
    treatment = _first(
        payload,
        "treatment_strategy",
        "treatment_arm",
        "treatment_group",
        "策略B",
        "实验策略",
        "新策略",
    )
    if control is None or treatment is None:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "control_strategy and treatment_strategy are required",
            field="control_strategy",
        )
    control = str(control).strip()
    treatment = str(treatment).strip()
    if not control or not treatment or control == treatment:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "the two strategy identifiers must be non-empty and distinct",
            field="control_strategy",
        )

    raw_keys = _first(
        payload,
        "stratification_keys",
        "stratify_keys",
        "strata",
        "分层键",
    )
    if raw_keys is None:
        raw_keys = ["station_id", "shift_id"]
    if isinstance(raw_keys, str):
        raw_keys = [raw_keys]
    if not isinstance(raw_keys, (list, tuple)) or not raw_keys:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "stratification_keys must be a non-empty list",
            field="stratification_keys",
        )
    keys = [str(key).strip() for key in raw_keys if str(key).strip()]
    categories = [classify_stratum_key(key) for key in keys]
    if not keys or categories.count("station_id") != 1 or categories.count("shift_id") != 1:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "stratification_keys must contain exactly one station key and one shift key",
            field="stratification_keys",
        )
    if len(set(keys)) != len(keys):
        raise BusinessError(
            "E_INVALID_CONFIG",
            "stratification_keys contains duplicates",
            field="stratification_keys",
        )

    target_ratio = _normalize_ratio(
        _first(
            payload,
            "target_ratio",
            "target_treatment_ratio",
            "allocation_ratio",
            "target_allocation",
            "treatment_ratio",
        ),
        "target_ratio",
        0.5,
    )
    ratio_tolerance = _normalize_ratio(
        _first(
            payload,
            "ratio_tolerance",
            "allocation_tolerance",
            "balance_tolerance",
            "tolerance",
        ),
        "ratio_tolerance",
        0.1,
        allow_zero=True,
    )

    raw_seed = _first(payload, "hash_seed", "seed", "random_seed")
    if raw_seed is None:
        raw_seed = defaults.get("hash_seed", 0)

    sequential_raw = _first(
        payload,
        "sequential",
        "sequential_test",
        "sequential_testing",
        "sequential_config",
    )
    if sequential_raw is None:
        sequential_raw = {}
    if isinstance(sequential_raw, (list, tuple)):
        sequential_raw = {"alpha_spending": list(sequential_raw)}
    if not isinstance(sequential_raw, Mapping):
        raise BusinessError(
            "E_INVALID_CONFIG", "sequential must be an object", field="sequential"
        )
    merged_sequential = dict(sequential_raw)
    top_level_aliases = {
        "alpha": ("alpha", "test_alpha", "significance_level"),
        "spending_function": (
            "spending_function",
            "alpha_spending_function",
            "alpha_function",
        ),
        "max_looks": ("max_looks", "planned_looks", "look_count", "looks"),
        "alpha_spending": (
            "alpha_spending",
            "alpha_schedule",
            "alpha_boundaries",
        ),
        "confidence_level": ("confidence_level", "ci_level"),
        "min_continuous_samples_per_group": (
            "min_continuous_samples_per_group",
            "minimum_continuous_samples_per_group",
            "min_group_size",
        ),
        "min_proportion_samples_per_group": (
            "min_proportion_samples_per_group",
            "minimum_proportion_samples_per_group",
        ),
    }
    for canonical_key, aliases in top_level_aliases.items():
        if canonical_key in merged_sequential:
            continue
        for alias in aliases:
            if alias in merged_sequential:
                merged_sequential[canonical_key] = merged_sequential[alias]
                break
            if alias in payload:
                merged_sequential[canonical_key] = payload[alias]
                break

    try:
        alpha = float(merged_sequential.get("alpha", 0.05))
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_CONFIG", "sequential.alpha must be numeric", field="alpha"
        ) from exc
    if not 0.0 < alpha < 1.0:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "sequential.alpha must be between 0 and 1",
            field="alpha",
        )
    spending_function = _normalize_spending_function(
        merged_sequential.get("spending_function")
    )
    try:
        max_looks = int(merged_sequential.get("max_looks", 10))
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "sequential.max_looks must be an integer",
            field="max_looks",
        ) from exc
    if max_looks < 1:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "sequential.max_looks must be at least 1",
            field="max_looks",
        )

    try:
        confidence_level = float(
            merged_sequential.get("confidence_level", 0.95)
        )
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "sequential.confidence_level must be numeric",
            field="confidence_level",
        ) from exc
    if not 0.0 < confidence_level < 1.0:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "sequential.confidence_level must be between 0 and 1",
            field="confidence_level",
        )

    try:
        min_continuous = int(
            merged_sequential.get("min_continuous_samples_per_group", 3)
        )
        min_proportion = int(
            merged_sequential.get("min_proportion_samples_per_group", 5)
        )
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "minimum sample sizes must be integers",
            field="min_continuous_samples_per_group",
        ) from exc
    if min_continuous < 2 or min_proportion < 1:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "minimum sample sizes are too small",
            field="min_continuous_samples_per_group",
        )

    explicit_schedule = merged_sequential.get("alpha_spending")
    normalized_schedule: list[float] | None = None
    if explicit_schedule is not None:
        if not isinstance(explicit_schedule, (list, tuple)) or not explicit_schedule:
            raise BusinessError(
                "E_INVALID_CONFIG",
                "sequential.alpha_spending must be a non-empty list",
                field="alpha_spending",
            )
        normalized_schedule = []
        previous = 0.0
        for index, value in enumerate(explicit_schedule, start=1):
            try:
                numeric = float(value)
            except (TypeError, ValueError) as exc:
                raise BusinessError(
                    "E_INVALID_CONFIG",
                    "sequential.alpha_spending entries must be numeric",
                    field="alpha_spending",
                ) from exc
            if numeric < previous or numeric > alpha:
                raise BusinessError(
                    "E_INVALID_CONFIG",
                    "sequential.alpha_spending must be cumulative and non-decreasing",
                    field="alpha_spending",
                )
            normalized_schedule.append(stable_number(numeric, 12))
            previous = numeric

    start_raw = _first(
        payload, "experiment_start", "start_time", "started_at", "实验开始时间"
    )
    if start_raw is None:
        start_raw = defaults.get("experiment_start")
    if start_raw is None:
        start_dt = datetime(1970, 1, 1, tzinfo=timezone.utc)
    elif isinstance(start_raw, datetime):
        start_dt = start_raw
    else:
        start_dt = parse_timestamp(start_raw, field="experiment_start")

    try:
        exposure_window = int(
            _first(
                payload,
                "exposure_window_seconds",
                "exposure_period_seconds",
                "dedup_window_seconds",
            )
            or 3600
        )
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "exposure_window_seconds must be an integer",
            field="exposure_window_seconds",
        ) from exc
    if exposure_window < 1:
        raise BusinessError(
            "E_INVALID_CONFIG",
            "exposure_window_seconds must be positive",
            field="exposure_window_seconds",
        )

    metric_ranges = _normalize_ranges(
        _first(payload, "metric_ranges", "ranges", "metric_limits")
    )

    config = {
        "name": name,
        "control_strategy": control,
        "treatment_strategy": treatment,
        "stratification_keys": keys,
        "target_ratio": target_ratio,
        "ratio_tolerance": ratio_tolerance,
        "hash_seed": raw_seed,
        "experiment_start": to_utc_iso(start_dt),
        "exposure_window_seconds": exposure_window,
        "sequential": {
            "alpha": stable_number(alpha, 12),
            "spending_function": spending_function,
            "max_looks": max_looks,
            "alpha_spending": normalized_schedule,
            "confidence_level": stable_number(confidence_level, 12),
            "min_continuous_samples_per_group": min_continuous,
            "min_proportion_samples_per_group": min_proportion,
        },
        "metric_ranges": metric_ranges,
        "created_at": defaults.get("created_at") or to_utc_iso(utc_now()),
    }
    return config


def _extract_records(payload: Any, *aliases: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, Mapping):
        for key in ("records", *aliases, "items"):
            if key in payload:
                value = payload[key]
                if not isinstance(value, list):
                    raise BusinessError(
                        "E_BATCH_FORMAT",
                        f"'{key}' must be a list",
                        field=key,
                    )
                return value
        if any(
            key in payload
            for key in (
                "event_id",
                "exposure_id",
                "station_id",
                "station",
                "metric",
            )
        ):
            return [payload]
    raise BusinessError(
        "E_BATCH_FORMAT",
        "request body must be a list or an object containing a records list",
        field="records",
    )


def _binary_value(value: Any, spec: MetricSpec) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"1", "true", "yes", "pass"}:
            return 1.0
        if normalized in {"0", "false", "no", "fail"}:
            return 0.0
        if spec.key == "alarm":
            if normalized in {"alarm", "报警", "超标", "超限", "发生报警"}:
                return 1.0
            if normalized in {"normal", "正常", "未超标", "未报警", "无报警"}:
                return 0.0
        else:
            if normalized in {"达标", "合格", "正常", "compliant", "passing"}:
                return 1.0
            if normalized in {"不达标", "不合格", "超标", "异常", "non_compliant"}:
                return 0.0
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        numeric = float(value)
        if numeric in (0.0, 1.0):
            return numeric
    raise BusinessError(
        "E_INVALID_METRIC_VALUE",
        "proportion metrics require a boolean or 0/1 value",
        field="value",
    )


def _metric_value(value: Any, spec: MetricSpec, bounds: Mapping[str, Any]) -> float:
    if spec.kind == "proportion":
        return _binary_value(value, spec)
    if isinstance(value, bool):
        raise BusinessError(
            "E_INVALID_METRIC_VALUE",
            f"{spec.key} requires a numeric value",
            field="value",
        )
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_METRIC_VALUE",
            f"{spec.key} requires a numeric value",
            field="value",
        ) from exc
    if not math.isfinite(numeric):
        raise BusinessError(
            "E_INVALID_METRIC_VALUE",
            f"{spec.key} must be finite",
            field="value",
        )
    minimum = bounds.get("min")
    maximum = bounds.get("max")
    if minimum is not None and numeric < float(minimum):
        raise BusinessError(
            "E_INVALID_METRIC_VALUE",
            f"{spec.key} value {numeric} is below the valid minimum {minimum}",
            field="value",
        )
    if maximum is not None and numeric > float(maximum):
        raise BusinessError(
            "E_INVALID_METRIC_VALUE",
            f"{spec.key} value {numeric} is above the valid maximum {maximum}",
            field="value",
        )
    return numeric


def _rejection(
    index: int, error: BusinessError, *, event_id: Any = None
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "record_index": index,
        "record_number": index + 1,
        "status": "rejected",
        "code": error.code,
        "message": error.message,
        "field": error.field,
    }
    if event_id is not None:
        result["event_id"] = str(event_id)
    return result


class ExperimentService:
    def __init__(self, state_path: str | os.PathLike[str] | None = None) -> None:
        path_value = (
            str(state_path)
            if state_path is not None
            else os.environ.get("EXPERIMENT_STATE_PATH", str(DEFAULT_STATE_PATH))
        )
        self.state_path = None if path_value == ":memory:" else Path(path_value)
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {"version": 1, "experiments": {}}
        self._load()

    def _load(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        with self.state_path.open("r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if not isinstance(loaded, dict) or not isinstance(
            loaded.get("experiments"), dict
        ):
            raise RuntimeError(f"invalid experiment state file: {self.state_path}")
        self._state = loaded

    def _save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_name(
            f".{self.state_path.name}.{os.getpid()}.tmp"
        )
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                self._state,
                handle,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.state_path)

    def _experiment(self, name: str) -> dict[str, Any]:
        experiment = self._state["experiments"].get(name)
        if experiment is None:
            raise BusinessError(
                "E_EXPERIMENT_NOT_FOUND",
                f"experiment '{name}' does not exist",
                field="experiment_name",
                status_code=404,
            )
        return experiment

    def create_experiment(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            raw_name = _first(
                payload, "experiment_name", "name", "experiment", "experiment_id"
            )
            if isinstance(payload.get("config"), Mapping):
                raw_name = _first(
                    payload["config"],
                    "experiment_name",
                    "name",
                    "experiment",
                    "experiment_id",
                )
            existing = (
                self._state["experiments"].get(str(raw_name).strip())
                if raw_name is not None
                else None
            )
            defaults = existing["config"] if existing is not None else None
            config = normalize_config(payload, defaults=defaults)
            name = config["name"]

            if existing is not None:
                if canonical_json(existing["config"]) != canonical_json(config):
                    raise BusinessError(
                        "E_EXPERIMENT_CONFIG_CONFLICT",
                        f"experiment '{name}' already exists with a different configuration",
                        field="experiment_name",
                        status_code=409,
                    )
                return {
                    "experiment": copy.deepcopy(existing["config"]),
                    "created": False,
                    "message": "experiment already exists with identical configuration",
                }

            experiment = {
                "config": config,
                "exposures": {},
                "exposure_id_index": {},
                "events": {},
                "quarantine": {},
                "analysis_count": 0,
                "next_exposure_sequence": 1,
                "next_event_sequence": 1,
                "diagnostics": {
                    "exposure_duplicates_ignored": 0,
                    "event_duplicates_ignored": 0,
                    "quarantined_events_total": 0,
                    "quarantine_resolved_total": 0,
                    "rejected_by_code": {},
                },
            }
            self._state["experiments"][name] = experiment
            self._save()
            return {
                "experiment": copy.deepcopy(config),
                "created": True,
                "message": "experiment created",
            }

    def list_experiments(self) -> dict[str, Any]:
        with self._lock:
            names = sorted(self._state["experiments"])
            return {
                "experiments": [
                    {
                        "name": name,
                        "created_at": self._state["experiments"][name]["config"][
                            "created_at"
                        ],
                    }
                    for name in names
                ],
                "count": len(names),
            }

    def delete_experiment(self, name: str) -> dict[str, Any]:
        with self._lock:
            self._experiment(name)
            del self._state["experiments"][name]
            self._save()
            return {"experiment": name, "deleted": True}

    def _assign(
        self, experiment: Mapping[str, Any], stratum: Mapping[str, str]
    ) -> tuple[str, str]:
        config = experiment["config"]
        stratum_key = canonical_stratum(
            stratum, config["stratification_keys"]
        )
        arm = assign_arm(
            config["hash_seed"],
            stratum_key,
            config["target_ratio"],
            config["control_strategy"],
            config["treatment_strategy"],
        )
        return stratum_key, arm

    def assign_preview(self, name: str, payload: Any) -> dict[str, Any]:
        with self._lock:
            experiment = self._experiment(name)
            config = experiment["config"]
            if isinstance(payload, Mapping) and "keys" in payload:
                records = _extract_records({"records": payload["keys"]})
            else:
                records = _extract_records(payload, "keys", "stratification_keys")
            results: list[dict[str, Any]] = []
            rejected: list[dict[str, Any]] = []
            for index, record in enumerate(records):
                if not isinstance(record, Mapping):
                    error = BusinessError(
                        "E_INVALID_RECORD", "record must be a JSON object"
                    )
                    rejected.append(_rejection(index, error))
                    continue
                try:
                    stratum, _, station, shift = _record_stratum(
                        record, config["stratification_keys"]
                    )
                    stratum_key, arm = self._assign(experiment, stratum)
                except BusinessError as error:
                    rejected.append(_rejection(index, error))
                    continue
                results.append(
                    {
                        "record_index": index,
                        "record_number": index + 1,
                        "status": "assigned",
                        "station_id": station,
                        "shift_id": shift,
                        "stratum_key": stratum_key,
                        "strategy": arm,
                    }
                )
            return {
                "experiment": name,
                "received": len(records),
                "assigned": len(results),
                "rejected": len(rejected),
                "assignments": results,
                "rejections": rejected,
            }

    def _diagnostic_reject(
        self, experiment: dict[str, Any], code: str
    ) -> None:
        counts = experiment["diagnostics"]["rejected_by_code"]
        counts[code] = counts.get(code, 0) + 1

    def ingest_exposures(self, name: str, payload: Any) -> dict[str, Any]:
        with self._lock:
            experiment = self._experiment(name)
            config = experiment["config"]
            records = _extract_records(payload, "exposures", "exposure_records")
            results: list[dict[str, Any]] = []
            accepted = duplicates = rejected = 0
            changed = False
            start_dt = parse_timestamp(
                config["experiment_start"], field="experiment_start"
            )

            for index, raw_record in enumerate(records):
                if not isinstance(raw_record, Mapping):
                    error = BusinessError(
                        "E_INVALID_RECORD", "record must be a JSON object"
                    )
                    self._diagnostic_reject(experiment, error.code)
                    results.append(_rejection(index, error))
                    rejected += 1
                    continue
                try:
                    stratum, stratum_key, station, shift = _record_stratum(
                        raw_record, config["stratification_keys"]
                    )
                    supplied_strategy = _first(
                        raw_record, "strategy", "arm", "assigned_strategy"
                    )
                    timestamp_raw = _first(
                        raw_record, "timestamp", "event_time", "exposed_at", "time"
                    )
                    if timestamp_raw is None:
                        exposure_dt = start_dt
                    else:
                        exposure_dt = parse_timestamp(
                            timestamp_raw, field="timestamp"
                        )
                    if exposure_dt < start_dt:
                        raise BusinessError(
                            "E_EXPOSURE_BEFORE_EXPERIMENT",
                            "exposure timestamp is earlier than experiment_start",
                            field="timestamp",
                        )
                    _, arm = self._assign(experiment, stratum)
                    if (
                        supplied_strategy is not None
                        and str(supplied_strategy) != arm
                    ):
                        raise BusinessError(
                            "E_STRATEGY_MISMATCH",
                            f"supplied strategy '{supplied_strategy}' conflicts with deterministic assignment '{arm}'",
                            field="strategy",
                        )
                    period_raw = _first(
                        raw_record, "period_id", "exposure_period", "period"
                    )
                    if period_raw is not None:
                        period_id = str(period_raw)
                    else:
                        epoch = exposure_dt.timestamp()
                        bucket = math.floor(
                            epoch / config["exposure_window_seconds"]
                        )
                        period_id = f"bucket:{bucket}"
                    exposure_id_raw = _first(
                        raw_record, "exposure_id", "exposure_key", "id"
                    )
                    if (
                        exposure_id_raw is not None
                        and not str(exposure_id_raw).strip()
                    ):
                        raise BusinessError(
                            "E_INVALID_EXPOSURE_ID",
                            "exposure_id must not be empty",
                            field="exposure_id",
                        )
                    exposure_id = (
                        str(exposure_id_raw).strip()
                        if exposure_id_raw is not None
                        else "exposure:"
                        + hashlib.sha256(
                            canonical_json(
                                [stratum_key, arm, period_id]
                            ).encode("utf-8")
                        ).hexdigest()[:24]
                    )
                    normalized = {
                        "exposure_id": exposure_id,
                        "station_id": station,
                        "shift_id": shift,
                        "stratum": stratum,
                        "stratum_key": stratum_key,
                        "strategy": arm,
                        "timestamp": to_utc_iso(exposure_dt),
                        "period_id": period_id,
                    }
                    fingerprint = canonical_json(normalized)
                    dedup_key = canonical_json(
                        [stratum_key, arm, period_id]
                    )

                    existing = experiment["exposures"].get(dedup_key)
                    if existing is not None:
                        experiment["diagnostics"][
                            "exposure_duplicates_ignored"
                        ] += 1
                        results.append(
                            {
                                "record_index": index,
                                "record_number": index + 1,
                                "status": "duplicate",
                                "code": "E_DUPLICATE_EXPOSURE_IGNORED",
                                "exposure_id": existing["exposure_id"],
                                "strategy": arm,
                                "stratum_key": stratum_key,
                                "message": "same stratum, strategy and period already counted",
                            }
                        )
                        duplicates += 1
                        continue

                    indexed_dedup_key = experiment["exposure_id_index"].get(
                        exposure_id
                    )
                    if indexed_dedup_key is not None:
                        existing = experiment["exposures"].get(
                            indexed_dedup_key
                        )
                        existing_fingerprint = (
                            None
                            if existing is None
                            else canonical_json(
                                {
                                    key: existing[key]
                                    for key in normalized
                                }
                            )
                        )
                        if existing_fingerprint != fingerprint:
                            raise BusinessError(
                                "E_DUPLICATE_EXPOSURE_CONFLICT",
                                f"exposure_id '{exposure_id}' was already used with different data",
                                field="exposure_id",
                            )
                        experiment["diagnostics"][
                            "exposure_duplicates_ignored"
                        ] += 1
                        results.append(
                            {
                                "record_index": index,
                                "record_number": index + 1,
                                "status": "duplicate",
                                "code": "E_DUPLICATE_EXPOSURE_IGNORED",
                                "exposure_id": exposure_id,
                                "strategy": arm,
                                "stratum_key": stratum_key,
                            }
                        )
                        duplicates += 1
                        continue

                    normalized["sequence"] = experiment[
                        "next_exposure_sequence"
                    ]
                    experiment["next_exposure_sequence"] += 1
                    experiment["exposures"][dedup_key] = normalized
                    experiment["exposure_id_index"][exposure_id] = dedup_key
                    results.append(
                        {
                            "record_index": index,
                            "record_number": index + 1,
                            "status": "accepted",
                            "exposure_id": exposure_id,
                            "station_id": station,
                            "shift_id": shift,
                            "stratum_key": stratum_key,
                            "strategy": arm,
                            "period_id": period_id,
                        }
                    )
                    accepted += 1
                    changed = True
                except BusinessError as error:
                    self._diagnostic_reject(experiment, error.code)
                    results.append(_rejection(index, error))
                    rejected += 1

            if changed or duplicates or rejected:
                self._save()
            return {
                "experiment": name,
                "batch_type": "exposures",
                "received": len(records),
                "accepted": accepted,
                "duplicates": duplicates,
                "rejected": rejected,
                "analysis_count": experiment["analysis_count"],
                "results": results,
            }

    def _resolve_event(
        self,
        experiment: Mapping[str, Any],
        record: Mapping[str, Any],
    ) -> tuple[dict[str, str], str, str, str, str, dict[str, Any]]:
        config = experiment["config"]
        explicit_exposure_id = _first(
            record, "exposure_id", "exposure_key", "exposure"
        )
        explicit_exposure = None
        if explicit_exposure_id is not None:
            exposure_id = str(explicit_exposure_id).strip()
            if not exposure_id:
                raise BusinessError(
                    "E_INVALID_EXPOSURE_ID",
                    "exposure_id must not be empty",
                    field="exposure_id",
                )
            dedup_key = experiment["exposure_id_index"].get(exposure_id)
            if dedup_key is None:
                raise BusinessError(
                    "E_UNKNOWN_EXPOSURE",
                    f"event cannot be attributed: exposure_id '{exposure_id}' is unknown",
                    field="exposure_id",
                    status_code=200,
                )
            explicit_exposure = experiment["exposures"].get(dedup_key)
            if explicit_exposure is None:
                raise BusinessError(
                    "E_UNKNOWN_EXPOSURE",
                    f"event cannot be attributed: exposure_id '{exposure_id}' is unknown",
                    field="exposure_id",
                    status_code=200,
                )

        has_stratum_fields = any(
            classify_stratum_key(key) is not None for key in record
        ) or any(
            isinstance(record.get(container), Mapping)
            for container in ("stratum", "stratifiers", "layers", "keys", "dimensions")
        )
        if explicit_exposure is not None:
            stratum = explicit_exposure["stratum"]
            stratum_key = explicit_exposure["stratum_key"]
            station = explicit_exposure["station_id"]
            shift = explicit_exposure["shift_id"]
            if has_stratum_fields:
                supplied, supplied_key, supplied_station, supplied_shift = (
                    _record_stratum(record, config["stratification_keys"])
                )
                if supplied_key != stratum_key:
                    raise BusinessError(
                        "E_EXPOSURE_STRATUM_MISMATCH",
                        "event stratifiers do not match the referenced exposure",
                        field="stratification_keys",
                    )
                stratum = supplied
                station = supplied_station
                shift = supplied_shift
            return (
                stratum,
                stratum_key,
                station,
                shift,
                explicit_exposure["strategy"],
                explicit_exposure,
            )

        stratum, stratum_key, station, shift = _record_stratum(
            record, config["stratification_keys"]
        )
        matching_exposure = None
        for exposure in experiment["exposures"].values():
            if exposure["stratum_key"] == stratum_key:
                matching_exposure = exposure
                break
        if matching_exposure is None:
            raise BusinessError(
                "E_UNKNOWN_EXPOSURE",
                "event cannot be attributed to any known exposure for this stratum",
                field="stratification_keys",
                status_code=200,
            )
        return (
            stratum,
            stratum_key,
            station,
            shift,
            matching_exposure["strategy"],
            matching_exposure,
        )

    def ingest_events(self, name: str, payload: Any) -> dict[str, Any]:
        with self._lock:
            experiment = self._experiment(name)
            config = experiment["config"]
            records = _extract_records(payload, "events", "event_records")
            results: list[dict[str, Any]] = []
            accepted = duplicates = rejected = quarantined = 0
            changed = False
            start_dt = parse_timestamp(
                config["experiment_start"], field="experiment_start"
            )

            for index, raw_record in enumerate(records):
                if not isinstance(raw_record, Mapping):
                    error = BusinessError(
                        "E_INVALID_RECORD", "record must be a JSON object"
                    )
                    self._diagnostic_reject(experiment, error.code)
                    results.append(_rejection(index, error))
                    rejected += 1
                    continue

                event_id_raw = _first(
                    raw_record, "event_id", "event_key", "id"
                )
                if event_id_raw is None or not str(event_id_raw).strip():
                    error = BusinessError(
                        "E_MISSING_EVENT_ID",
                        "event_id is required for idempotent accumulation",
                        field="event_id",
                    )
                    self._diagnostic_reject(experiment, error.code)
                    results.append(_rejection(index, error))
                    rejected += 1
                    continue
                event_id = str(event_id_raw).strip()

                try:
                    metric_raw = _first(
                        raw_record, "metric", "metric_name", "indicator"
                    )
                    if metric_raw is None:
                        raise BusinessError(
                            "E_MISSING_METRIC",
                            "metric is required",
                            field="metric",
                        )
                    spec = normalize_metric_name(metric_raw)
                    if spec is None:
                        raise BusinessError(
                            "E_UNKNOWN_METRIC",
                            f"unknown metric '{metric_raw}'",
                            field="metric",
                        )

                    timestamp_raw = _first(
                        raw_record,
                        "timestamp",
                        "event_time",
                        "occurred_at",
                        "time",
                    )
                    if timestamp_raw is None:
                        raise BusinessError(
                            "E_MISSING_TIMESTAMP",
                            "event timestamp is required",
                            field="timestamp",
                        )
                    event_dt = parse_timestamp(
                        timestamp_raw, field="timestamp"
                    )
                    if event_dt < start_dt:
                        raise BusinessError(
                            "E_EVENT_BEFORE_EXPERIMENT",
                            "event timestamp is earlier than experiment_start",
                            field="timestamp",
                        )

                    value_raw = _first(
                        raw_record, "value", "metric_value", "reading"
                    )
                    if value_raw is None:
                        raise BusinessError(
                            "E_MISSING_METRIC_VALUE",
                            "metric value is required",
                            field="value",
                        )
                    value = _metric_value(
                        value_raw,
                        spec,
                        config["metric_ranges"][spec.key],
                    )

                    existing_event = experiment["events"].get(event_id)
                    if existing_event is not None:
                        duplicate_matches = bool(
                            existing_event["metric"] == spec.key
                            and existing_event["value"]
                            == stable_number(value, 12)
                            and existing_event["timestamp"]
                            == to_utc_iso(event_dt)
                        )
                        explicit_exposure_id = _first(
                            raw_record,
                            "exposure_id",
                            "exposure_key",
                            "exposure",
                        )
                        has_stratum_fields = any(
                            classify_stratum_key(key) is not None
                            for key in raw_record
                        ) or any(
                            isinstance(raw_record.get(container), Mapping)
                            for container in (
                                "stratum",
                                "stratifiers",
                                "layers",
                                "keys",
                                "dimensions",
                            )
                        )
                        if has_stratum_fields:
                            duplicate_stratum = _record_stratum(
                                raw_record, config["stratification_keys"]
                            )
                            duplicate_matches = bool(
                                duplicate_matches
                                and duplicate_stratum[1]
                                == existing_event["stratum_key"]
                            )
                        if explicit_exposure_id is not None:
                            duplicate_matches = bool(
                                duplicate_matches
                                and str(explicit_exposure_id)
                                == existing_event["exposure_id"]
                            )
                        if not has_stratum_fields and explicit_exposure_id is None:
                            duplicate_matches = False
                        supplied_duplicate_strategy = _first(
                            raw_record,
                            "strategy",
                            "arm",
                            "assigned_strategy",
                        )
                        if (
                            supplied_duplicate_strategy is not None
                            and str(supplied_duplicate_strategy)
                            != existing_event["strategy"]
                        ):
                            duplicate_matches = False
                        if not duplicate_matches:
                            raise BusinessError(
                                "E_DUPLICATE_EVENT_CONFLICT",
                                f"event_id '{event_id}' was already accepted with different data",
                                field="event_id",
                            )
                        experiment["diagnostics"][
                            "event_duplicates_ignored"
                        ] += 1
                        results.append(
                            {
                                "record_index": index,
                                "record_number": index + 1,
                                "status": "duplicate",
                                "code": "E_DUPLICATE_EVENT_IGNORED",
                                "event_id": event_id,
                                "metric": spec.key,
                            }
                        )
                        duplicates += 1
                        changed = True
                        continue

                    try:
                        (
                            stratum,
                            stratum_key,
                            station,
                            shift,
                            expected_strategy,
                            exposure,
                        ) = self._resolve_event(experiment, raw_record)
                    except BusinessError as error:
                        if error.code != "E_UNKNOWN_EXPOSURE":
                            raise
                        normalized_unknown = {
                            "event_id": event_id,
                            "metric": spec.key,
                            "value": stable_number(value, 12),
                            "timestamp": to_utc_iso(event_dt),
                        }
                        unknown_stratum = None
                        explicit_unknown_exposure = _first(
                            raw_record,
                            "exposure_id",
                            "exposure_key",
                            "exposure",
                        )
                        try:
                            unknown_stratum = _record_stratum(
                                raw_record,
                                config["stratification_keys"],
                            )
                            normalized_unknown["stratum_key"] = (
                                unknown_stratum[1]
                            )
                        except BusinessError:
                            pass
                        if explicit_unknown_exposure is not None:
                            normalized_unknown["exposure_id"] = str(
                                explicit_unknown_exposure
                            )
                        existing_quarantine = experiment["quarantine"].get(
                            event_id
                        )
                        if existing_quarantine is not None:
                            if (
                                existing_quarantine["fingerprint"]
                                != canonical_json(normalized_unknown)
                            ):
                                raise BusinessError(
                                    "E_DUPLICATE_EVENT_CONFLICT",
                                    f"event_id '{event_id}' was already quarantined with different data",
                                    field="event_id",
                                )
                            experiment["diagnostics"][
                                "event_duplicates_ignored"
                            ] += 1
                            results.append(
                                {
                                    "record_index": index,
                                    "record_number": index + 1,
                                    "status": "quarantined",
                                    "code": "E_UNKNOWN_EXPOSURE",
                                    "event_id": event_id,
                                    "message": "duplicate quarantined event ignored",
                                }
                            )
                            duplicates += 1
                            continue
                        quarantine_entry = {
                            "event_id": event_id,
                            "code": "E_UNKNOWN_EXPOSURE",
                            "message": error.message,
                            "metric": spec.key,
                            "value": stable_number(value, 12),
                            "timestamp": to_utc_iso(event_dt),
                            "fingerprint": canonical_json(normalized_unknown),
                        }
                        if unknown_stratum is not None:
                            quarantine_entry["stratum_key"] = unknown_stratum[1]
                            quarantine_entry["station_id"] = unknown_stratum[2]
                            quarantine_entry["shift_id"] = unknown_stratum[3]
                        experiment["quarantine"][event_id] = quarantine_entry
                        experiment["diagnostics"][
                            "quarantined_events_total"
                        ] += 1
                        results.append(
                            {
                                "record_index": index,
                                "record_number": index + 1,
                                "status": "quarantined",
                                "code": "E_UNKNOWN_EXPOSURE",
                                "event_id": event_id,
                                "message": error.message,
                            }
                        )
                        quarantined += 1
                        changed = True
                        continue

                    supplied_strategy = _first(
                        raw_record, "strategy", "arm", "assigned_strategy"
                    )
                    if (
                        supplied_strategy is not None
                        and str(supplied_strategy) != expected_strategy
                    ):
                        raise BusinessError(
                            "E_STRATEGY_MISMATCH",
                            f"supplied strategy '{supplied_strategy}' conflicts with assigned strategy '{expected_strategy}'",
                            field="strategy",
                        )

                    normalized = {
                        "event_id": event_id,
                        "metric": spec.key,
                        "value": stable_number(value, 12),
                        "timestamp": to_utc_iso(event_dt),
                        "station_id": station,
                        "shift_id": shift,
                        "stratum_key": stratum_key,
                        "strategy": expected_strategy,
                        "exposure_id": exposure["exposure_id"],
                    }
                    fingerprint = canonical_json(normalized)

                    existing_quarantine = experiment["quarantine"].get(
                        event_id
                    )
                    if existing_quarantine is not None:
                        comparable = {
                            "event_id": event_id,
                            "metric": spec.key,
                            "value": stable_number(value, 12),
                            "timestamp": to_utc_iso(event_dt),
                        }
                        explicit_resolved_exposure = _first(
                            raw_record,
                            "exposure_id",
                            "exposure_key",
                            "exposure",
                        )
                        try:
                            comparable["stratum_key"] = _record_stratum(
                                raw_record,
                                config["stratification_keys"],
                            )[1]
                        except BusinessError:
                            pass
                        if explicit_resolved_exposure is not None:
                            comparable["exposure_id"] = str(
                                explicit_resolved_exposure
                            )
                        if existing_quarantine[
                            "fingerprint"
                        ] != canonical_json(comparable):
                            raise BusinessError(
                                "E_DUPLICATE_EVENT_CONFLICT",
                                f"event_id '{event_id}' was already quarantined with different data",
                                field="event_id",
                            )
                        del experiment["quarantine"][event_id]
                        experiment["diagnostics"][
                            "quarantine_resolved_total"
                        ] += 1

                    normalized["sequence"] = experiment["next_event_sequence"]
                    normalized["fingerprint"] = fingerprint
                    experiment["next_event_sequence"] += 1
                    experiment["events"][event_id] = normalized
                    results.append(
                        {
                            "record_index": index,
                            "record_number": index + 1,
                            "status": "accepted",
                            "event_id": event_id,
                            "metric": spec.key,
                            "strategy": expected_strategy,
                            "station_id": station,
                            "shift_id": shift,
                            "stratum_key": stratum_key,
                        }
                    )
                    accepted += 1
                    changed = True
                except BusinessError as error:
                    self._diagnostic_reject(experiment, error.code)
                    results.append(_rejection(index, error, event_id=event_id))
                    rejected += 1

            if accepted > 0:
                experiment["analysis_count"] += 1
            if changed or duplicates or rejected or quarantined:
                self._save()
            return {
                "experiment": name,
                "batch_type": "events",
                "received": len(records),
                "accepted": accepted,
                "duplicates": duplicates,
                "rejected": rejected,
                "quarantined": quarantined,
                "analysis_count": experiment["analysis_count"],
                "results": results,
            }

    def ingest_batch(self, name: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise BusinessError(
                "E_BATCH_FORMAT", "batch request must be a JSON object"
            )
        exposures_present = isinstance(payload.get("exposures"), list)
        events_present = isinstance(payload.get("events"), list)
        if not exposures_present and not events_present:
            raise BusinessError(
                "E_BATCH_FORMAT",
                "batch must contain an exposures list and/or an events list",
            )
        response: dict[str, Any] = {"experiment": name}
        if exposures_present:
            response["exposures"] = self.ingest_exposures(
                name, {"records": payload["exposures"]}
            )
        if events_present:
            response["events"] = self.ingest_events(
                name, {"records": payload["events"]}
            )
        experiment = self._state["experiments"].get(name, {})
        response["analysis_count"] = experiment.get("analysis_count", 0)
        return response

    def _allocation_row(
        self,
        control_count: int,
        treatment_count: int,
        config: Mapping[str, Any],
    ) -> dict[str, Any]:
        total = control_count + treatment_count
        target = float(config["target_ratio"])
        tolerance = float(config["ratio_tolerance"])
        observed = treatment_count / total if total else None
        deviation = abs(observed - target) if observed is not None else None
        hash_collapse = bool(total > 0 and (control_count == 0 or treatment_count == 0))
        deviates = bool(deviation is not None and deviation > tolerance)
        if hash_collapse:
            classification = "hash_collapse"
        elif deviates:
            classification = "ratio_deviation"
        else:
            classification = "consistent"
        return {
            "control": control_count,
            "treatment": treatment_count,
            "total": total,
            "treatment_ratio": stable_number(observed),
            "control_ratio": stable_number(
                control_count / total if total else None
            ),
            "control_treatment_ratio": (
                stable_number(treatment_count / control_count)
                if control_count > 0
                else None
            ),
            "treatment_to_control_ratio": (
                stable_number(treatment_count / control_count)
                if control_count > 0
                else None
            ),
            "target_ratio": stable_number(target),
            "absolute_deviation": stable_number(deviation),
            "tolerance": stable_number(tolerance),
            "deviates": deviates,
            "hash_collapse": hash_collapse,
            "classification": classification,
        }

    def _allocation_report(
        self, experiment: Mapping[str, Any]
    ) -> dict[str, Any]:
        config = experiment["config"]
        control = config["control_strategy"]
        treatment = config["treatment_strategy"]
        by_station: dict[str, list[int]] = {}
        by_shift: dict[str, list[int]] = {}
        by_stratum: dict[tuple[str, str], list[int]] = {}
        total_control = 0
        total_treatment = 0

        exposures = sorted(
            experiment["exposures"].values(),
            key=lambda item: int(item["sequence"]),
        )
        for exposure in exposures:
            is_treatment = exposure["strategy"] == treatment
            is_control = exposure["strategy"] == control
            station_counts = by_station.setdefault(
                exposure["station_id"], [0, 0]
            )
            shift_counts = by_shift.setdefault(
                exposure["shift_id"], [0, 0]
            )
            stratum_counts = by_stratum.setdefault(
                (exposure["station_id"], exposure["shift_id"]), [0, 0]
            )
            for counts in (station_counts, shift_counts, stratum_counts):
                if is_control:
                    counts[0] += 1
                elif is_treatment:
                    counts[1] += 1
            if is_control:
                total_control += 1
            elif is_treatment:
                total_treatment += 1

        station_rows = {
            key: self._allocation_row(
                by_station[key][0], by_station[key][1], config
            )
            for key in sorted(by_station)
        }
        shift_rows = {
            key: self._allocation_row(
                by_shift[key][0], by_shift[key][1], config
            )
            for key in sorted(by_shift)
        }
        stratum_rows = [
            {
                "station_id": station,
                "shift_id": shift,
                **self._allocation_row(
                    by_stratum[(station, shift)][0],
                    by_stratum[(station, shift)][1],
                    config,
                ),
            }
            for station, shift in sorted(by_stratum)
        ]
        overall = self._allocation_row(
            total_control, total_treatment, config
        )

        collapses: list[dict[str, Any]] = []
        ratio_deviations: list[dict[str, Any]] = []
        for station, row in station_rows.items():
            item = {"dimension": "station", "key": station, **row}
            if row["hash_collapse"]:
                collapses.append(item)
            elif row["deviates"]:
                ratio_deviations.append(item)
        for shift, row in shift_rows.items():
            item = {"dimension": "shift", "key": shift, **row}
            if row["hash_collapse"]:
                collapses.append(item)
            elif row["deviates"]:
                ratio_deviations.append(item)
        # A full station+shift intersection is assigned as one unit, so it is
        # expected to contain exactly one arm. Collapse diagnostics apply to the
        # station and shift dimensions, not to this intersection.

        overall_deviation = bool(overall["deviates"])
        if overall_deviation and collapses:
            status = "overall_ratio_deviation_and_hash_collapse"
        elif overall_deviation:
            status = "overall_ratio_deviation"
        elif collapses:
            status = "hash_collapse"
        elif ratio_deviations:
            status = "stratum_ratio_deviation"
        else:
            status = "ok"

        return {
            "target_treatment_ratio": stable_number(config["target_ratio"]),
            "tolerance": stable_number(config["ratio_tolerance"]),
            "overall": overall,
            "by_station": station_rows,
            "by_shift": shift_rows,
            "by_stratum": stratum_rows,
            "diagnosis": {
                "status": status,
                "overall_ratio_deviation": {
                    "detected": overall_deviation,
                    "observed_treatment_ratio": overall["treatment_ratio"],
                    "absolute_deviation": overall["absolute_deviation"],
                    "tolerance": overall["tolerance"],
                },
                "hash_collapses": collapses,
                "stratum_ratio_deviations": ratio_deviations,
            },
        }

    def _decision(
        self, metrics: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, Any]:
        critical = [metrics[key] for key in CRITICAL_METRICS]
        crossed = [
            metric["metric"] for metric in critical if metric["crossed"]
        ]
        directions = {
            metric["direction"]
            for metric in critical
            if metric["eligible"]
            and metric["direction"] not in {"undetermined", "no_difference"}
        }
        conflicts = []
        if "treatment_better" in directions and "control_better" in directions:
            conflicts = [
                {
                    "metric": metric["metric"],
                    "direction": metric["direction"],
                    "effect": metric["effect"],
                    "p_value": metric["p_value"],
                    "crossed": metric["crossed"],
                }
                for metric in critical
                if metric["direction"]
                in {"treatment_better", "control_better"}
            ]

        ineligible = [
            metric["metric"] for metric in critical if not metric["eligible"]
        ]
        all_crossed = len(crossed) == len(CRITICAL_METRICS)
        reasons: list[str] = []

        if ineligible:
            decision = "continue"
            reasons.append(
                "critical metrics still have insufficient or undetermined samples: "
                + ", ".join(ineligible)
            )
        elif conflicts:
            decision = "continue"
            reasons.append(
                "critical metric effect directions conflict; a single crossed "
                "boundary is not sufficient to stop"
            )
        elif not all_crossed:
            decision = "continue"
            reasons.append(
                "not all critical metric alpha-spending boundaries have been crossed"
            )
        elif directions == {"treatment_better"}:
            decision = "promote"
            reasons.append(
                "all critical metrics crossed their sequential boundaries and "
                "consistently favor the treatment strategy"
            )
        elif directions == {"control_better"}:
            decision = "stop"
            reasons.append(
                "all critical metrics crossed their sequential boundaries and "
                "consistently favor the control strategy"
            )
        else:
            decision = "continue"
            reasons.append(
                "critical metrics do not show a coherent beneficial or harmful direction"
            )

        labels = {
            "continue": "继续观察",
            "stop": "停止",
            "promote": "推广",
        }
        return {
            "decision": decision,
            "recommendation": decision,
            "decision_label": labels[decision],
            "recommendation_label": labels[decision],
            "reasons": reasons,
            "critical_metrics": list(CRITICAL_METRICS),
            "boundary_crossed_metrics": crossed,
            "all_critical_boundaries_crossed": all_crossed,
            "directional_conflicts": conflicts,
            "critical_ineligible_metrics": ineligible,
        }

    def report(self, name: str) -> dict[str, Any]:
        with self._lock:
            experiment = self._experiment(name)
            config = experiment["config"]
            control = config["control_strategy"]
            treatment = config["treatment_strategy"]
            sequential_config = config["sequential"]
            look = int(experiment["analysis_count"])
            boundary_look = max(1, look)
            alpha_spent, incremental_alpha = cumulative_alpha_spent(
                boundary_look,
                float(sequential_config["alpha"]),
                sequential_config["spending_function"],
                int(sequential_config["max_looks"]),
                sequential_config["alpha_spending"],
            )
            information_fraction = min(
                boundary_look / int(sequential_config["max_looks"]), 1.0
            )

            values: dict[str, dict[str, list[float]]] = {
                spec.key: {control: [], treatment: []}
                for spec in METRIC_SPECS
            }
            for event in sorted(
                experiment["events"].values(),
                key=lambda item: int(item["sequence"]),
            ):
                metric = event["metric"]
                strategy = event["strategy"]
                if (
                    metric in values
                    and strategy in values[metric]
                ):
                    values[metric][strategy].append(float(event["value"]))

            metrics: dict[str, dict[str, Any]] = {}
            for spec in METRIC_SPECS:
                minimum = (
                    int(sequential_config["min_continuous_samples_per_group"])
                    if spec.kind == "continuous"
                    else int(
                        sequential_config["min_proportion_samples_per_group"]
                    )
                )
                result = effect_and_interval(
                    values[spec.key][control],
                    values[spec.key][treatment],
                    spec,
                    minimum,
                    float(sequential_config["confidence_level"]),
                )
                sequential = self._sequential_fields(
                    result,
                    boundary_look,
                    alpha_spent,
                    incremental_alpha,
                )
                metric_record = {
                    "metric": spec.key,
                    "kind": spec.kind,
                    "unit": spec.unit,
                    "better_direction": spec.better_direction,
                    "critical": spec.key in CRITICAL_METRICS,
                    **result,
                    **sequential,
                }
                metrics[spec.key] = metric_record

            exposure_counts = {control: 0, treatment: 0}
            for exposure in experiment["exposures"].values():
                arm = exposure["strategy"]
                if arm in exposure_counts:
                    exposure_counts[arm] += 1

            metric_sample_sizes = {
                spec.key: {
                    "control": metrics[spec.key]["control"]["n"],
                    "treatment": metrics[spec.key]["treatment"]["n"],
                    "total": metrics[spec.key]["control"]["n"]
                    + metrics[spec.key]["treatment"]["n"],
                }
                for spec in METRIC_SPECS
            }
            diagnostics_state = experiment["diagnostics"]
            quarantine_items = [
                {
                    "event_id": item["event_id"],
                    "code": item["code"],
                    "message": item["message"],
                    "metric": item.get("metric"),
                    "value": item.get("value"),
                    "timestamp": item.get("timestamp"),
                    "stratum_key": item.get("stratum_key"),
                    "station_id": item.get("station_id"),
                    "shift_id": item.get("shift_id"),
                }
                for _, item in sorted(experiment["quarantine"].items())
            ]
            rejection_counts = {
                key: diagnostics_state["rejected_by_code"][key]
                for key in sorted(
                    diagnostics_state["rejected_by_code"]
                )
            }

            decision = self._decision(metrics)
            report = {
                "experiment": {
                    "name": config["name"],
                    "control_strategy": control,
                    "treatment_strategy": treatment,
                    "stratification_keys": list(
                        config["stratification_keys"]
                    ),
                    "target_ratio": config["target_ratio"],
                    "ratio_tolerance": config["ratio_tolerance"],
                    "hash_seed": config["hash_seed"],
                    "experiment_start": config["experiment_start"],
                    "sequential": {
                        "alpha": sequential_config["alpha"],
                        "spending_function": sequential_config[
                            "spending_function"
                        ],
                        "max_looks": sequential_config["max_looks"],
                        "alpha_spending": list(
                            sequential_config["alpha_spending"]
                            or []
                        ),
                        "confidence_level": sequential_config[
                            "confidence_level"
                        ],
                        "min_continuous_samples_per_group": sequential_config[
                            "min_continuous_samples_per_group"
                        ],
                        "min_proportion_samples_per_group": sequential_config[
                            "min_proportion_samples_per_group"
                        ],
                    },
                },
                "analysis": {
                    "analysis_count": look,
                    "information_fraction": stable_number(
                        information_fraction
                    ),
                    "alpha": sequential_config["alpha"],
                    "spending_function": sequential_config[
                        "spending_function"
                    ],
                    "cumulative_alpha_spent": stable_number(
                        alpha_spent, 12
                    ),
                    "incremental_alpha_spent": stable_number(
                        incremental_alpha, 12
                    ),
                    "boundary_z": self._boundary_z(alpha_spent),
                    "boundary_p": stable_number(alpha_spent, 12),
                },
                "sample_sizes": {
                    "exposures": {
                        "control": exposure_counts[control],
                        "treatment": exposure_counts[treatment],
                        "total": exposure_counts[control]
                        + exposure_counts[treatment],
                    },
                    "metrics": metric_sample_sizes,
                },
                "metrics": metrics,
                "allocation_report": self._allocation_report(experiment),
                "decision": decision,
                "recommendation": decision["decision"],
                "recommendation_label": decision["decision_label"],
                "diagnostics": {
                    "exposure_duplicates_ignored": diagnostics_state[
                        "exposure_duplicates_ignored"
                    ],
                    "event_duplicates_ignored": diagnostics_state[
                        "event_duplicates_ignored"
                    ],
                    "quarantined_event_count": len(
                        experiment["quarantine"]
                    ),
                    "quarantined_events_total": diagnostics_state[
                        "quarantined_events_total"
                    ],
                    "quarantine_resolved_total": diagnostics_state[
                        "quarantine_resolved_total"
                    ],
                    "rejected_by_code": rejection_counts,
                    "quarantine": quarantine_items,
                },
            }
            return report

    @staticmethod
    def _boundary_z(alpha_spent: float) -> float | None:
        if not 0.0 < alpha_spent < 1.0:
            return None
        from statistics import NormalDist

        return stable_number(
            NormalDist().inv_cdf(1.0 - alpha_spent / 2.0), 12
        )

    def _sequential_fields(
        self,
        result: Mapping[str, Any],
        look: int,
        alpha_spent: float,
        incremental_alpha: float,
    ) -> dict[str, Any]:
        from app.statistics import sequential_test

        return sequential_test(
            dict(result),
            look,
            alpha_spent,
            alpha_spent,
            incremental_alpha,
        )
