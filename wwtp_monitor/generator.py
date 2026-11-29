"""Deterministic instrument stream and query generation for demos/tests."""

from __future__ import annotations

import random
from typing import Iterable, Sequence

from .models import Measurement, QuerySpec


DEFAULT_SECTIONS = ("influent", "biochemical", "secondary", "effluent")
DEFAULT_ITEMS = ("COD", "NH3_N", "TP", "pH", "flow")
VALUE_RANGES = {
    "COD": (20.0, 90.0),
    "NH3_N": (0.3, 12.0),
    "TP": (0.05, 3.5),
    "pH": (6.0, 8.8),
    "flow": (80.0, 520.0),
}


def generate_stream(
    *,
    seed: int = 42,
    count: int = 120,
    start_ts_ms: int = 1_700_000_000_000,
    interval_ms: int = 1_000,
    plant_ids: Sequence[str] = ("PLANT-01",),
    sections: Sequence[str] = DEFAULT_SECTIONS,
    item_codes: Sequence[str] = DEFAULT_ITEMS,
    duplicate_probability: float = 0.03,
) -> list[Measurement]:
    """Generate a reproducible stream, including occasional key corrections.

    A correction reuses the exact composite key (same plant/process/item/time)
    and is appended later.  The cache upserts it while the reference filter
    keeps the last stream occurrence, exercising the no-duplicate replay rule.
    """

    if count < 0:
        raise ValueError("count must be non-negative")
    if not plant_ids or not sections or not item_codes:
        raise ValueError("plant_ids, sections and item_codes must be non-empty")
    if not 0.0 <= duplicate_probability <= 1.0:
        raise ValueError("duplicate_probability must be between 0 and 1")
    rng = random.Random(seed)
    records: list[Measurement] = []
    for index in range(count):
        if records and rng.random() < duplicate_probability:
            original = rng.choice(records)
            section = original.process_section
            item = original.item_code
            sample_ts = original.sample_ts_ms
            plant = original.plant_id
        else:
            plant = rng.choice(list(plant_ids))
            section = rng.choice(list(sections))
            item = rng.choice(list(item_codes))
            sample_ts = start_ts_ms + index * interval_ms
        low, high = VALUE_RANGES.get(item, (0.0, 100.0))
        value = round(rng.uniform(low, high), 3)
        status_roll = rng.random()
        if status_roll < 0.90:
            status = 0
        elif status_roll < 0.98:
            status = 1
        else:
            status = 2
        records.append(Measurement(plant, section, item, sample_ts, value, status))
    return records


def generate_queries(
    records: Iterable[Measurement],
    *,
    seed: int = 7,
    count: int = 8,
    plant_ids: Sequence[str] | None = None,
    sections: Sequence[str] = DEFAULT_SECTIONS,
    item_codes: Sequence[str] = DEFAULT_ITEMS,
    interval_ms: int = 1_000,
) -> list[QuerySpec]:
    """Generate deterministic closed-interval queries anchored on real records."""

    materialized = list(records)
    if not materialized:
        raise ValueError("records must not be empty")
    rng = random.Random(seed)
    queries: list[QuerySpec] = []
    for index in range(count):
        anchor = materialized[rng.randrange(len(materialized))]
        start = anchor.sample_ts_ms - rng.randint(0, 4 * interval_ms)
        end = anchor.sample_ts_ms + rng.randint(0, 10 * interval_ms)
        selected_sections = {anchor.process_section}
        selected_items = {anchor.item_code}
        for candidate in rng.sample(
            list(sections), k=min(rng.randint(0, 2), len(sections))
        ):
            selected_sections.add(candidate)
        for candidate in rng.sample(
            list(item_codes), k=min(rng.randint(0, 2), len(item_codes))
        ):
            selected_items.add(candidate)
        selected_plants = None
        if plant_ids is not None and index % 3 == 0:
            selected_plants = list(plant_ids)
        queries.append(
            QuerySpec(
                sections=selected_sections,
                item_codes=selected_items,
                start_ts_ms=start,
                end_ts_ms=end,
                plant_ids=selected_plants,
            )
        )
    return queries

