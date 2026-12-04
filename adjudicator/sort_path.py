"""External sort aggregation with bounded runs and multiway merge."""

from __future__ import annotations

import heapq
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .config import AggregationSpec
from .io_utils import (
    ensure_directory,
    iter_jsonl,
    json_line,
    write_json,
)
from .model import (
    DetectionRecord,
    GroupKey,
    GroupValue,
    group_key_bytes,
    group_key_text,
    group_results_payload,
    make_group_key,
    record_sort_key,
)


@dataclass
class SortAggregationResult:
    groups: Dict[GroupKey, GroupValue]
    report: dict
    run_ledger: List[dict]
    merge_ledger: List[dict]
    per_group_landing: List[dict]


@dataclass
class _Landing:
    initial_run_records: int = 0
    initial_run_bytes: int = 0
    initial_runs: set = field(default_factory=set)
    merge_records: int = 0
    merge_bytes: int = 0
    merge_runs: set = field(default_factory=set)


def _write_run(
    root: str,
    relative_path: str,
    run_id: int,
    kind: str,
    records: List[DetectionRecord],
    mode: str,
    landing: Dict[GroupKey, _Landing],
    initial_write: bool,
) -> dict:
    path = os.path.join(root, relative_path)
    ensure_directory(os.path.dirname(path))
    entry_count = 0
    byte_count = 0
    first_key: Optional[GroupKey] = None
    last_key: Optional[GroupKey] = None
    with open(path, "wb") as handle:
        for record in records:
            key = make_group_key(record, mode)
            if first_key is None:
                first_key = key
            last_key = key
            line = json_line(record.to_dict())
            handle.write(line)
            entry_count += 1
            byte_count += len(line)
            item = landing.setdefault(key, _Landing())
            if initial_write:
                item.initial_run_records += 1
                item.initial_run_bytes += len(line)
                item.initial_runs.add(run_id)
            else:
                item.merge_records += 1
                item.merge_bytes += len(line)
                item.merge_runs.add(run_id)
    return {
        "run_id": run_id,
        "kind": kind,
        "first_group_key": (
            group_key_text(first_key, mode) if first_key is not None else None
        ),
        "last_group_key": (
            group_key_text(last_key, mode) if last_key is not None else None
        ),
        "entry_count": entry_count,
        "record_bytes": byte_count,
        "relative_path": relative_path,
    }


def _merge_run_group(
    root: str,
    input_runs: List[dict],
    output_run_id: int,
    relative_path: str,
    mode: str,
    landing: Dict[GroupKey, _Landing],
    kind: str,
) -> dict:
    path = os.path.join(root, relative_path)
    ensure_directory(os.path.dirname(path))
    iterators = [
        (
            DetectionRecord.from_dict(value)
            for value in iter_jsonl(os.path.join(root, item["relative_path"]))
        )
        for item in input_runs
    ]
    entry_count = 0
    byte_count = 0
    first_key: Optional[GroupKey] = None
    last_key: Optional[GroupKey] = None
    with open(path, "wb") as handle:
        for record in heapq.merge(
            *iterators, key=lambda rec: record_sort_key(rec, mode)
        ):
            key = make_group_key(record, mode)
            if first_key is None:
                first_key = key
            last_key = key
            line = json_line(record.to_dict())
            handle.write(line)
            entry_count += 1
            byte_count += len(line)
            item = landing.setdefault(key, _Landing())
            item.merge_records += 1
            item.merge_bytes += len(line)
            item.merge_runs.add(output_run_id)
    return {
        "run_id": output_run_id,
        "kind": kind,
        "first_group_key": (
            group_key_text(first_key, mode) if first_key is not None else None
        ),
        "last_group_key": (
            group_key_text(last_key, mode) if last_key is not None else None
        ),
        "entry_count": entry_count,
        "record_bytes": byte_count,
        "relative_path": relative_path,
        "input_run_ids": [item["run_id"] for item in input_runs],
    }


def run_sort_aggregation(
    records: List[DetectionRecord],
    spec: AggregationSpec,
    root: str,
) -> SortAggregationResult:
    budget = spec.memory_budget
    mode = spec.group_key_mode
    buffer_size = budget.sort_buffer_records
    fan_in = budget.merge_fan_in
    sort_root = os.path.join(root, "sort")
    ensure_directory(sort_root)

    landing: Dict[GroupKey, _Landing] = {}
    initial_runs: List[dict] = []
    initial_count = (len(records) + buffer_size - 1) // buffer_size
    for index in range(initial_count):
        chunk = list(
            records[index * buffer_size : (index + 1) * buffer_size]
        )
        chunk.sort(key=lambda rec: record_sort_key(rec, mode))
        run_id = index + 1
        relative = f"sort/runs/run-{run_id:06d}.jsonl"
        initial_runs.append(
            _write_run(
                root,
                relative,
                run_id,
                "initial",
                chunk,
                mode,
                landing,
                initial_write=True,
            )
        )

    next_run_id = initial_count + 1
    current_runs = initial_runs
    merge_passes: List[dict] = []
    pass_no = 0

    while len(current_runs) > fan_in:
        pass_no += 1
        output_runs: List[dict] = []
        for offset in range(0, len(current_runs), fan_in):
            group = current_runs[offset : offset + fan_in]
            output_id = next_run_id
            next_run_id += 1
            relative = f"sort/merge/pass-{pass_no:03d}/run-{output_id:06d}.jsonl"
            output_runs.append(
                _merge_run_group(
                    root,
                    group,
                    output_id,
                    relative,
                    mode,
                    landing,
                    kind="intermediate-merge",
                )
            )
        merge_passes.append(
            {
                "pass_no": pass_no,
                "kind": "intermediate",
                "input_run_ids": [item["run_id"] for item in current_runs],
                "input_entries": sum(item["entry_count"] for item in current_runs),
                "output_run_ids": [item["run_id"] for item in output_runs],
                "output_entries": sum(item["entry_count"] for item in output_runs),
                "output_runs": output_runs,
            }
        )
        current_runs = output_runs

    if len(current_runs) == 1:
        final_run = current_runs[0]
    else:
        pass_no += 1
        output_id = next_run_id
        relative = f"sort/merge/final-{output_id:06d}.jsonl"
        final_run = _merge_run_group(
            root,
            current_runs,
            output_id,
            relative,
            mode,
            landing,
            kind="final-merge",
        )
        merge_passes.append(
            {
                "pass_no": pass_no,
                "kind": "final",
                "input_run_ids": [item["run_id"] for item in current_runs],
                "input_entries": sum(item["entry_count"] for item in current_runs),
                "output_run_ids": [final_run["run_id"]],
                "output_entries": final_run["entry_count"],
                "output_runs": [final_run],
            }
        )

    groups: Dict[GroupKey, GroupValue] = {}
    final_path = os.path.join(root, final_run["relative_path"])
    for raw in iter_jsonl(final_path):
        record = DetectionRecord.from_dict(raw)
        key = make_group_key(record, mode)
        previous = groups.get(key)
        if previous is None:
            groups[key] = GroupValue(1, record.amplitude)
        else:
            groups[key] = GroupValue(
                previous.count + 1, previous.amplitude_sum + record.amplitude
            )

    initial_spill_records = len(records) if initial_count > 1 else 0
    initial_spill_bytes = (
        sum(item["record_bytes"] for item in initial_runs)
        if initial_count > 1
        else 0
    )

    landing_payload = []
    for key, item in sorted(
        landing.items(), key=lambda pair: group_key_bytes(pair[0], mode)
    ):
        landing_payload.append(
            {
                "group_key": group_key_text(key, mode),
                "initial_run_records": item.initial_run_records,
                "initial_run_segments": len(item.initial_runs),
                "initial_run_bytes": item.initial_run_bytes,
                "merge_records": item.merge_records,
                "merge_segments": len(item.merge_runs),
                "merge_bytes": item.merge_bytes,
                "total_records_written": item.initial_run_records
                + item.merge_records,
                "total_bytes_written": item.initial_run_bytes
                + item.merge_bytes,
            }
        )

    groups_payload = group_results_payload(
        groups,
        mode,
        source_path=["sort", *final_run["relative_path"].split("/")[1:]],
    )
    write_json(os.path.join(sort_root, "groups.json"), groups_payload)

    disk_records_total = sum(
        item.initial_run_records + item.merge_records
        for item in landing.values()
    )
    disk_bytes_total = sum(
        item.initial_run_bytes + item.merge_bytes
        for item in landing.values()
    )
    report = {
        "sort_buffer_records": buffer_size,
        "merge_fan_in": fan_in,
        "initial_run_count": initial_count,
        "sort_segment_count": initial_count,
        "merge_pass_count": len(merge_passes),
        "final_run_id": final_run["run_id"],
        "spill_records": initial_spill_records,
        "spill_bytes": initial_spill_bytes,
        "disk_records_total": disk_records_total,
        "disk_bytes_total": disk_bytes_total,
        "run_ledger": initial_runs,
        "merge_ledger": merge_passes,
        "group_count": len(groups),
    }
    write_json(os.path.join(sort_root, "run_ledger.json"), initial_runs)
    write_json(os.path.join(sort_root, "merge_ledger.json"), merge_passes)
    write_json(os.path.join(sort_root, "landing.json"), landing_payload)

    return SortAggregationResult(
        groups=groups,
        report=report,
        run_ledger=initial_runs,
        merge_ledger=merge_passes,
        per_group_landing=landing_payload,
    )
