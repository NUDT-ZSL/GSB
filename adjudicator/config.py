"""Configuration loading and strict, field-addressed validation."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional

from .errors import ConfigError


SPEC_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


@dataclass(frozen=True)
class DistributionConfig:
    mode: str
    concentrated_component_count: int = 0
    concentrated_component_share_percent: int = 0
    concentrated_channels_per_component: int = 0
    concentrated_channel_share_percent: int = 0
    skew_ratio_percent: int = 0
    skew_component_index: int = 0
    skew_channel_no: int = 1

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "concentrated_component_count": self.concentrated_component_count,
            "concentrated_component_share_percent": self.concentrated_component_share_percent,
            "concentrated_channels_per_component": self.concentrated_channels_per_component,
            "concentrated_channel_share_percent": self.concentrated_channel_share_percent,
            "skew_ratio_percent": self.skew_ratio_percent,
            "skew_component_index": self.skew_component_index,
            "skew_channel_no": self.skew_channel_no,
        }


@dataclass(frozen=True)
class DetectionConfig:
    dataset_id: str
    seed: int
    seed_source: str
    record_count: int
    component_count: int
    channels_per_component: int
    channel_count_min: int
    channel_count_max: int
    max_channel_no: int
    amplitude_min: int
    amplitude_max: int
    defect_rate_permille: int
    timestamp_start: str
    timestamp_step_seconds: int
    head_group_fraction_percent: int
    distribution: DistributionConfig

    def as_dict(self) -> dict:
        return {
            "dataset_id": self.dataset_id,
            "seed": self.seed,
            "seed_source": self.seed_source,
            "record_count": self.record_count,
            "component_count": self.component_count,
            "channels_per_component": self.channels_per_component,
            "channel_count_min": self.channel_count_min,
            "channel_count_max": self.channel_count_max,
            "max_channel_no": self.max_channel_no,
            "amplitude_min": self.amplitude_min,
            "amplitude_max": self.amplitude_max,
            "defect_rate_permille": self.defect_rate_permille,
            "timestamp_start": self.timestamp_start,
            "timestamp_step_seconds": self.timestamp_step_seconds,
            "head_group_fraction_percent": self.head_group_fraction_percent,
            "distribution": self.distribution.as_dict(),
        }


@dataclass(frozen=True)
class MemoryBudget:
    sort_buffer_records: int
    merge_fan_in: int
    hash_partition_count: int
    hash_bucket_records: int

    def as_dict(self) -> dict:
        return {
            "sort_buffer_records": self.sort_buffer_records,
            "merge_fan_in": self.merge_fan_in,
            "hash_partition_count": self.hash_partition_count,
            "hash_bucket_records": self.hash_bucket_records,
        }


@dataclass(frozen=True)
class AggregationSpec:
    spec_id: str
    group_key_mode: str
    count_target: str
    sum_target: str
    memory_budget: MemoryBudget

    def as_dict(self) -> dict:
        return {
            "spec_id": self.spec_id,
            "group_key_mode": self.group_key_mode,
            "count_target": self.count_target,
            "sum_target": self.sum_target,
            "memory_budget": self.memory_budget.as_dict(),
        }


def _load_json(path: str, source_field: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"configuration file not found: {path}", source_field) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read configuration file: {exc}", source_field) from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}",
            source_field,
        ) from exc
    if not isinstance(value, dict):
        raise ConfigError("configuration root must be a JSON object", source_field)
    return value


def _int_field(
    value: dict,
    field: str,
    prefix: str,
    default: Optional[int] = None,
    minimum: Optional[int] = None,
    maximum: Optional[int] = None,
) -> int:
    path = f"{prefix}.{field}" if prefix else field
    if field not in value:
        if default is None:
            raise ConfigError(f"missing required field: {path}", path)
        result = default
    else:
        result = value[field]
    if isinstance(result, bool) or not isinstance(result, int):
        raise ConfigError(f"{path} must be an integer", path)
    if minimum is not None and result < minimum:
        raise ConfigError(f"{path} must be >= {minimum}", path)
    if maximum is not None and result > maximum:
        raise ConfigError(f"{path} must be <= {maximum}", path)
    return result


def _str_field(value: dict, field: str, prefix: str) -> str:
    path = f"{prefix}.{field}" if prefix else field
    if field not in value:
        raise ConfigError(f"missing required field: {path}", path)
    result = value[field]
    if not isinstance(result, str) or not result.strip():
        raise ConfigError(f"{path} must be a non-empty string", path)
    return result.strip()


def load_generator_seed(path: str, source_field: str = "generator_seed_file") -> int:
    value = _load_json(path, source_field)
    seed = _int_field(value, "seed", "", minimum=0)
    return seed


def _normalize_distribution_mode(value: str) -> str:
    aliases = {
        "balanced": "balanced",
        "channel_concentration": "channel_concentration",
        "concentrated": "channel_concentration",
        "all_unique": "all_unique",
        "unique": "all_unique",
        "single_skewed_key": "single_skewed_key",
        "single_skew": "single_skewed_key",
        "hot_key": "single_skewed_key",
    }
    return aliases.get(value, value)


def load_detection_config(path: str) -> DetectionConfig:
    raw = _load_json(path, "detection_config")

    dataset_id = _str_field(raw, "dataset_id", "")
    record_count = _int_field(raw, "record_count", "", minimum=1)
    component_count = _int_field(raw, "component_count", "", minimum=2)
    channels_per_component = _int_field(
        raw, "channels_per_component", "", minimum=1
    )
    channel_count_min = _int_field(
        raw,
        "channel_count_min",
        "",
        default=channels_per_component,
        minimum=1,
    )
    channel_count_max = _int_field(
        raw,
        "channel_count_max",
        "",
        default=channels_per_component,
        minimum=1,
    )
    max_channel_no = _int_field(
        raw,
        "max_channel_no",
        "",
        default=max(channels_per_component, channel_count_max),
        minimum=max(channel_count_max, 1),
    )
    if channel_count_min > channel_count_max:
        raise ConfigError(
            "channel_count_min must be <= channel_count_max",
            "channel_count_min",
        )
    if channel_count_max > max_channel_no:
        raise ConfigError(
            "channel_count_max must be <= max_channel_no",
            "channel_count_max",
        )
    if channels_per_component > max_channel_no:
        raise ConfigError(
            "channels_per_component must be <= max_channel_no",
            "channels_per_component",
        )

    amplitude_min = _int_field(raw, "amplitude_min", "", minimum=0)
    amplitude_max = _int_field(raw, "amplitude_max", "", minimum=0)
    if amplitude_min > amplitude_max:
        raise ConfigError(
            "amplitude_min must be <= amplitude_max", "amplitude_min"
        )
    defect_rate = _int_field(
        raw, "defect_rate_permille", "", default=0, minimum=0, maximum=1000
    )
    timestamp_start = _str_field(raw, "timestamp_start", "")
    try:
        datetime.fromisoformat(timestamp_start)
    except ValueError as exc:
        raise ConfigError(
            "timestamp_start must be an ISO-8601 timestamp", "timestamp_start"
        ) from exc
    timestamp_step = _int_field(
        raw, "timestamp_step_seconds", "", default=1, minimum=1
    )
    head_fraction = _int_field(
        raw,
        "head_group_fraction_percent",
        "",
        default=10,
        minimum=1,
        maximum=100,
    )

    distribution_raw = raw.get("distribution")
    if distribution_raw is None:
        raise ConfigError("missing required field: distribution", "distribution")
    if not isinstance(distribution_raw, dict):
        raise ConfigError("distribution must be an object", "distribution")

    mode_value = _str_field(distribution_raw, "mode", "distribution")
    mode = _normalize_distribution_mode(mode_value)
    if mode not in {
        "balanced",
        "channel_concentration",
        "all_unique",
        "single_skewed_key",
    }:
        raise ConfigError(
            f"unsupported distribution mode: {mode_value}", "distribution.mode"
        )

    concentrated_component_count = _int_field(
        distribution_raw,
        "concentrated_component_count",
        "distribution",
        default=0,
        minimum=0,
    )
    concentrated_component_share = _int_field(
        distribution_raw,
        "concentrated_component_share_percent",
        "distribution",
        default=50,
        minimum=0,
        maximum=100,
    )
    concentrated_channels = _int_field(
        distribution_raw,
        "concentrated_channels_per_component",
        "distribution",
        default=0,
        minimum=0,
    )
    concentrated_channel_share = _int_field(
        distribution_raw,
        "concentrated_channel_share_percent",
        "distribution",
        default=50,
        minimum=0,
        maximum=100,
    )
    skew_ratio = _int_field(
        distribution_raw,
        "skew_ratio_percent",
        "distribution",
        default=50,
        minimum=1,
        maximum=99,
    )
    skew_component_index = _int_field(
        distribution_raw,
        "skew_component_index",
        "distribution",
        default=0,
        minimum=0,
    )
    skew_channel_no = _int_field(
        distribution_raw,
        "skew_channel_no",
        "distribution",
        default=1,
        minimum=1,
    )

    if mode == "channel_concentration":
        if concentrated_component_count < 1:
            raise ConfigError(
                "concentrated_component_count must be >= 1 for channel_concentration",
                "distribution.concentrated_component_count",
            )
        if concentrated_component_count >= component_count:
            raise ConfigError(
                "concentrated_component_count must be < component_count",
                "distribution.concentrated_component_count",
            )
        if concentrated_channels < 1:
            raise ConfigError(
                "concentrated_channels_per_component must be >= 1 for channel_concentration",
                "distribution.concentrated_channels_per_component",
            )
    if mode == "single_skewed_key":
        if skew_component_index >= component_count:
            raise ConfigError(
                "skew_component_index must be < component_count",
                "distribution.skew_component_index",
            )
        if skew_channel_no > max_channel_no:
            raise ConfigError(
                "skew_channel_no must be <= max_channel_no",
                "distribution.skew_channel_no",
            )
    if mode == "all_unique":
        capacity = component_count * channels_per_component
        if record_count > capacity:
            raise ConfigError(
                f"record_count exceeds unique-key capacity {capacity}",
                "record_count",
            )

    seed_file_value = raw.get("generator_seed_file")
    inline_seed = raw.get("seed")
    if seed_file_value is None and inline_seed is None:
        raise ConfigError(
            "missing required field: generator_seed_file", "generator_seed_file"
        )
    if seed_file_value is not None and inline_seed is not None:
        raise ConfigError(
            "use either generator_seed_file or seed, not both",
            "generator_seed_file",
        )
    if inline_seed is not None:
        seed = _int_field(raw, "seed", "", minimum=0)
        seed_source = "inline"
    else:
        if not isinstance(seed_file_value, str) or not seed_file_value:
            raise ConfigError(
                "generator_seed_file must be a non-empty string",
                "generator_seed_file",
            )
        seed_path = seed_file_value
        if not os.path.isabs(seed_path):
            seed_path = os.path.join(os.path.dirname(os.path.abspath(path)), seed_path)
        seed = load_generator_seed(seed_path, "generator_seed_file")
        seed_source = seed_file_value

    distribution = DistributionConfig(
        mode=mode,
        concentrated_component_count=concentrated_component_count,
        concentrated_component_share_percent=concentrated_component_share,
        concentrated_channels_per_component=concentrated_channels,
        concentrated_channel_share_percent=concentrated_channel_share,
        skew_ratio_percent=skew_ratio,
        skew_component_index=skew_component_index,
        skew_channel_no=skew_channel_no,
    )

    return DetectionConfig(
        dataset_id=dataset_id,
        seed=seed,
        seed_source=seed_source,
        record_count=record_count,
        component_count=component_count,
        channels_per_component=channels_per_component,
        channel_count_min=channel_count_min,
        channel_count_max=channel_count_max,
        max_channel_no=max_channel_no,
        amplitude_min=amplitude_min,
        amplitude_max=amplitude_max,
        defect_rate_permille=defect_rate,
        timestamp_start=timestamp_start,
        timestamp_step_seconds=timestamp_step,
        head_group_fraction_percent=head_fraction,
        distribution=distribution,
    )


def _normalize_group_mode(value: str) -> str:
    aliases = {
        "component_channel": "component_channel",
        "component+channel": "component_channel",
        "channel_component": "channel_component",
        "component": "component",
        "channel": "channel",
    }
    return aliases.get(value, value)


def load_aggregation_spec(path: str) -> AggregationSpec:
    raw = _load_json(path, "aggregation_spec")
    spec_id = _str_field(raw, "spec_id", "")
    if not SPEC_ID_PATTERN.fullmatch(spec_id):
        raise ConfigError(
            "spec_id must match [A-Za-z0-9][A-Za-z0-9._-]{0,127}", "spec_id"
        )

    mode_value = _str_field(raw, "group_key_mode", "")
    mode = _normalize_group_mode(mode_value)
    if mode not in {"component_channel", "channel_component", "component", "channel"}:
        raise ConfigError(
            f"unsupported group_key_mode: {mode_value}", "group_key_mode"
        )

    count_target = _str_field(raw, "count_target", "")
    if count_target not in {"record_count", "count", "records"}:
        raise ConfigError(
            "count_target must be record_count", "count_target"
        )
    sum_target = _str_field(raw, "sum_target", "")
    if sum_target not in {"amplitude_sum", "sum", "amplitude"}:
        raise ConfigError(
            "sum_target must be amplitude_sum", "sum_target"
        )

    budget_raw = raw.get("memory_budget")
    if budget_raw is None:
        budget_raw = raw
        prefix = ""
    else:
        prefix = "memory_budget"
        if not isinstance(budget_raw, dict):
            raise ConfigError("memory_budget must be an object", "memory_budget")

    hash_bucket_key = (
        "hash_bucket_records"
        if "hash_bucket_records" in budget_raw
        else "hash_bucket_budget"
    )
    budget = MemoryBudget(
        sort_buffer_records=_int_field(
            budget_raw, "sort_buffer_records", prefix, minimum=1
        ),
        merge_fan_in=_int_field(
            budget_raw, "merge_fan_in", prefix, default=16, minimum=2
        ),
        hash_partition_count=_int_field(
            budget_raw,
            "hash_partition_count",
            prefix,
            default=8,
            minimum=1,
        ),
        hash_bucket_records=_int_field(
            budget_raw, hash_bucket_key, prefix, minimum=1
        ),
    )
    if budget.hash_partition_count > 4096:
        field = f"{prefix}.hash_partition_count" if prefix else "hash_partition_count"
        raise ConfigError("hash_partition_count must be <= 4096", field)

    return AggregationSpec(
        spec_id=spec_id,
        group_key_mode=mode,
        count_target="record_count",
        sum_target="amplitude_sum",
        memory_budget=budget,
    )
