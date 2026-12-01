"""样本键账本：加载、集合差集、重叠/缺失定位与计划一致性核对。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jsonio import read_jsonl
from .planner import ConsumptionPlan, KeySite


@dataclass
class RecordView:
    key: str
    run_id: str
    segment: str
    rank: int | None
    shard_id: str | None
    global_step: int | None
    mb_index: int | None
    mb_ordinal: int | None
    consumption_position: int | None
    shard_offset: int | None
    raw: dict[str, Any]

    @classmethod
    def from_dict(cls, record: dict[str, Any]) -> "RecordView":
        return cls(
            key=str(record["key"]),
            run_id=str(record.get("run_id", "")),
            segment=str(record.get("segment", "")),
            rank=_as_optional_int(record.get("rank")),
            shard_id=record.get("shard_id"),
            global_step=_as_optional_int(record.get("global_step")),
            mb_index=_as_optional_int(record.get("mb_index")),
            mb_ordinal=_as_optional_int(record.get("mb_ordinal")),
            consumption_position=_as_optional_int(record.get("consumption_position")),
            shard_offset=_as_optional_int(record.get("shard_offset")),
            raw=record,
        )

    def coordinate(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "segment": self.segment,
            "rank": self.rank,
            "global_step": self.global_step,
            "mb_index": self.mb_index,
            "mb_ordinal": self.mb_ordinal,
            "consumption_position": self.consumption_position,
            "shard_id": self.shard_id,
            "shard_offset": self.shard_offset,
        }


def _as_optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def load_ledger(path: str | Path) -> list[RecordView]:
    return [RecordView.from_dict(record) for record in read_jsonl(path)]


def keys_in_order(records: list[RecordView]) -> list[str]:
    return [record.key for record in records]


def diff_pair(
    before: list[RecordView],
    after: list[RecordView],
    *,
    universe: set[str] | None = None,
) -> dict[str, Any]:
    """对两次运行的消费账本做键集合差集，并按 after 消费顺序定位首个重叠。"""

    before_by_key: dict[str, RecordView] = {}
    before_duplicates: list[str] = []
    for record in before:
        if record.key in before_by_key:
            before_duplicates.append(record.key)
        else:
            before_by_key[record.key] = record

    after_by_key: dict[str, RecordView] = {}
    after_duplicates: list[str] = []
    for record in after:
        if record.key in after_by_key:
            after_duplicates.append(record.key)
        else:
            after_by_key[record.key] = record

    before_keys = set(before_by_key)
    after_keys = set(after_by_key)
    intersection = before_keys & after_keys
    overlap_entries: list[dict[str, Any]] = []
    first_overlap: dict[str, Any] | None = None
    for record in after:
        if record.key in before_by_key:
            entry = {
                "key": record.key,
                "after": record.coordinate(),
                "before": before_by_key[record.key].coordinate(),
            }
            overlap_entries.append(entry)
            if first_overlap is None:
                first_overlap = entry

    before_only = sorted(before_keys - after_keys)
    after_only = sorted(after_keys - before_keys)

    classification: dict[str, str] = {}
    missing_in_universe: list[str] = []
    if universe is not None:
        covered = before_keys | after_keys
        for key in sorted(universe):
            in_before = key in before_keys
            in_after = key in after_keys
            if in_before and in_after:
                classification[key] = "overlap_both_runs"
            elif in_before:
                classification[key] = "before_only"
            elif in_after:
                classification[key] = "after_only"
            else:
                classification[key] = "missing"
                missing_in_universe.append(key)
        extra = sorted((before_keys | after_keys) - universe)
    else:
        extra = []

    return {
        "before_record_count": len(before),
        "after_record_count": len(after),
        "before_unique_key_count": len(before_keys),
        "after_unique_key_count": len(after_keys),
        "overlap_key_count": len(intersection),
        "overlap_entries": overlap_entries,
        "first_overlap": first_overlap,
        "before_only_key_count": len(before_only),
        "after_only_key_count": len(after_only),
        "before_only_keys": before_only,
        "after_only_keys": after_only,
        "within_ledger_duplicate_keys": sorted(set(before_duplicates + after_duplicates)),
        "universe_size": len(universe) if universe is not None else None,
        "missing_keys_in_universe": missing_in_universe,
        "extra_keys_outside_universe": extra,
        "key_classification": classification,
        "no_duplication": len(intersection) == 0
        and not before_duplicates
        and not after_duplicates,
        "no_omission": universe is None or not missing_in_universe,
    }


def locate_key_in_plan(plan: ConsumptionPlan, key: str) -> dict[str, Any] | None:
    site: KeySite | None = plan.key_site_index().get(key)
    if site is None:
        return None
    return site.to_dict()


def first_missing_in_plan(plan: ConsumptionPlan, covered_keys: set[str]) -> dict[str, Any] | None:
    """按计划消费顺序返回第一个未被账本覆盖的位点（全局步+分片位置）。"""

    for site in plan.all_key_sites():
        if site.key not in covered_keys:
            return site.to_dict()
    return None


def verify_ledger_against_plan(
    records: list[RecordView],
    plan: ConsumptionPlan,
    *,
    mb_ordinal_range: tuple[int, int] | None = None,
    check_sequence: bool = True,
) -> dict[str, Any]:
    """逐记录核对账本坐标与键序列是否与位点计划一致。"""

    site_index = plan.key_site_index()
    mismatches: list[dict[str, Any]] = []
    expected_sequence: list[str] = []
    for site in plan.all_key_sites():
        if mb_ordinal_range is not None:
            start, end = mb_ordinal_range
            if not (start <= site.mb_ordinal < end):
                continue
        expected_sequence.append(site.key)

    actual_sequence = [record.key for record in records]
    sequence_matches: bool | None = None
    if check_sequence:
        sequence_matches = actual_sequence == expected_sequence
        if not sequence_matches:
            for position, (actual, expected) in enumerate(
                zip(actual_sequence, expected_sequence)
            ):
                if actual != expected:
                    mismatches.append(
                        {
                            "kind": "sequence_divergence",
                            "position": position,
                            "actual_key": actual,
                            "expected_key": expected,
                            "expected_site": site_index.get(expected).to_dict()
                            if expected in site_index
                            else None,
                        }
                    )
                    break
            if len(actual_sequence) != len(expected_sequence):
                mismatches.append(
                    {
                        "kind": "length_mismatch",
                        "actual_length": len(actual_sequence),
                        "expected_length": len(expected_sequence),
                    }
                )

    for record in records:
        site = site_index.get(record.key)
        if site is None:
            mismatches.append(
                {"kind": "key_not_in_plan", "key": record.key, "coordinate": record.coordinate()}
            )
            continue
        coord = record.coordinate()
        for field_name in ("rank", "global_step", "mb_index", "mb_ordinal", "shard_id"):
            actual_value = coord.get(field_name)
            expected_value = getattr(site, field_name)
            if actual_value is not None and actual_value != expected_value:
                mismatches.append(
                    {
                        "kind": "coordinate_mismatch",
                        "key": record.key,
                        "field": field_name,
                        "ledger_value": actual_value,
                        "plan_value": expected_value,
                    }
                )

    return {
        "record_count": len(records),
        "expected_count": len(expected_sequence),
        "sequence_matches": sequence_matches,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:20],
    }
