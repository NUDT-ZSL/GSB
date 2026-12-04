"""Deterministic multi-channel detection-record generator."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

from .config import AggregationSpec, DetectionConfig
from .model import (
    DetectionRecord,
    GroupKey,
    GroupValue,
    aggregate_records,
    make_group_key,
)


@dataclass
class GenerationResult:
    records: List[DetectionRecord]
    truth: Dict[GroupKey, GroupValue]
    component_channel_sets: Dict[str, List[int]]

    @property
    def record_count(self) -> int:
        return len(self.records)


def component_id(index: int) -> str:
    return f"COMP-{index + 1:04d}"


def _choose_weighted_partition(
    rng: random.Random,
    share_percent: int,
    hot_items: List,
    cold_items: List,
):
    if hot_items and cold_items:
        if rng.randrange(100) < share_percent:
            return hot_items[rng.randrange(len(hot_items))]
        return cold_items[rng.randrange(len(cold_items))]
    items = hot_items or cold_items
    return items[rng.randrange(len(items))]


def _build_component_channels(
    config: DetectionConfig, rng: random.Random
) -> Dict[str, List[int]]:
    result: Dict[str, List[int]] = {}
    available = list(range(1, config.max_channel_no + 1))
    distribution = config.distribution
    for index in range(config.component_count):
        item = component_id(index)
        count = rng.randint(config.channel_count_min, config.channel_count_max)
        channels = sorted(rng.sample(available, count))

        if distribution.mode == "channel_concentration":
            required = min(
                distribution.concentrated_channels_per_component, count
            )
            hot = sorted(rng.sample(channels, required))
            rest = [channel for channel in channels if channel not in hot]
            channels = hot + rest
        elif distribution.mode == "single_skewed_key":
            if index == distribution.skew_component_index:
                required_channel = distribution.skew_channel_no
                if required_channel not in channels:
                    channels[0] = required_channel
                channels.sort()
                channels.remove(required_channel)
                channels.insert(0, required_channel)

        result[item] = channels
    return result


def _all_unique_assignments(
    config: DetectionConfig,
) -> List[Tuple[str, int]]:
    assignments: List[Tuple[str, int]] = []
    for component_index in range(config.component_count):
        item = component_id(component_index)
        for channel_offset in range(config.channels_per_component):
            assignments.append((item, channel_offset + 1))
            if len(assignments) == config.record_count:
                return assignments
    return assignments


def _generate_assignments(
    config: DetectionConfig,
    component_channels: Dict[str, List[int]],
    rng: random.Random,
) -> List[Tuple[str, int]]:
    distribution = config.distribution
    mode = distribution.mode
    if mode == "all_unique":
        return _all_unique_assignments(config)

    components = list(component_channels)
    assignments: List[Tuple[str, int]] = []

    if mode == "single_skewed_key":
        skew_records = max(1, (config.record_count * distribution.skew_ratio_percent + 50) // 100)
        skew_component = component_id(distribution.skew_component_index)
        skew_key = (skew_component, distribution.skew_channel_no)
        assignments.extend([skew_key] * skew_records)
        remaining = config.record_count - skew_records
        for _ in range(remaining):
            chosen_component = components[rng.randrange(len(components))]
            channels = component_channels[chosen_component]
            assignments.append((chosen_component, channels[rng.randrange(len(channels))]))
        return assignments

    if mode == "channel_concentration":
        hot_components = components[: distribution.concentrated_component_count]
        cold_components = components[distribution.concentrated_component_count :]
        for _ in range(config.record_count):
            chosen_component = _choose_weighted_partition(
                rng,
                distribution.concentrated_component_share_percent,
                hot_components,
                cold_components,
            )
            channels = component_channels[chosen_component]
            hot_count = min(
                distribution.concentrated_channels_per_component, len(channels)
            )
            hot_channels = channels[:hot_count]
            cold_channels = channels[hot_count:]
            chosen_channel = _choose_weighted_partition(
                rng,
                distribution.concentrated_channel_share_percent,
                hot_channels,
                cold_channels,
            )
            assignments.append((chosen_component, chosen_channel))
        return assignments

    # balanced
    for _ in range(config.record_count):
        chosen_component = components[rng.randrange(len(components))]
        channels = component_channels[chosen_component]
        assignments.append((chosen_component, channels[rng.randrange(len(channels))]))
    return assignments


def generate_dataset(
    config: DetectionConfig, spec: AggregationSpec
) -> GenerationResult:
    """Generate a deterministic record set and its embedded aggregation truth."""

    rng = random.Random(config.seed)
    component_channels = _build_component_channels(config, rng)
    assignments = _generate_assignments(config, component_channels, rng)

    namespace = config.dataset_id.encode("utf-8")
    assignments.sort(key=lambda item: (item[0], item[1])) if config.distribution.mode == "all_unique" else None
    parsed_start = datetime.fromisoformat(config.timestamp_start)
    records: List[DetectionRecord] = []
    for index, (item, channel_no) in enumerate(assignments):
        if index % (len(namespace) + 1) == 0:
            # A deterministic namespace tap into the amplitude draw prevents
            # adjacent datasets sharing an identical amplitude sequence.
            rng.randrange(257)
        amplitude = rng.randint(config.amplitude_min, config.amplitude_max)
        defect_flag = 1 if rng.randrange(1000) < config.defect_rate_permille else 0
        detected_at = (
            parsed_start + timedelta(seconds=index * config.timestamp_step_seconds)
        ).isoformat()
        records.append(
            DetectionRecord(
                component_id=item,
                channel_no=channel_no,
                detected_at=detected_at,
                amplitude=amplitude,
                defect_flag=defect_flag,
            )
        )

    truth = aggregate_records(records, spec.group_key_mode)
    # Validate that the generator's grouping is canonical; this also makes the
    # truth independent from callers performing any later re-ordering.
    for record in records:
        make_group_key(record, spec.group_key_mode)
    return GenerationResult(
        records=records,
        truth=truth,
        component_channel_sets=component_channels,
    )
