"""Partitioned hash aggregation with deterministic overflow chains."""

from __future__ import annotations

import hashlib
import heapq
import os
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from .config import AggregationSpec
from .io_utils import ensure_directory, iter_jsonl, json_line, write_json
from .model import (
    DetectionRecord,
    GroupKey,
    GroupValue,
    group_key_bytes,
    group_key_text,
    group_results_payload,
    make_group_key,
)


@dataclass
class HashAggregationResult:
    groups: Dict[GroupKey, GroupValue]
    report: dict
    segment_manifest: List[dict]
    per_group_landing: List[dict]


@dataclass
class _HashLanding:
    routed_records: int = 0
    routed_bytes: int = 0
    spill_records: int = 0
    spill_bytes: int = 0
    spill_segments: set = field(default_factory=set)
    tail_records: int = 0
    tail_bytes: int = 0
    tail_segments: set = field(default_factory=set)


def stable_partition(key: GroupKey, mode: str, partition_count: int) -> int:
    digest = hashlib.sha256(group_key_bytes(key, mode)).digest()
    value = int.from_bytes(digest[:8], "big")
    return value % partition_count


def _partial_line(
    key: GroupKey, value: GroupValue, mode: str
) -> bytes:
    return json_line(
        {
            "key_parts": list(key),
            "group_key": group_key_text(key, mode),
            "count": value.count,
            "amplitude_sum": value.amplitude_sum,
        }
    )


def _write_partial_segment(
    root: str,
    partition_no: int,
    segment_no: int,
    kind: str,
    values: Dict[GroupKey, GroupValue],
    cumulative_count: int,
    mode: str,
) -> dict:
    relative = (
        f"hash/spills/partition-{partition_no:04d}/"
        f"segment-{segment_no:06d}.jsonl"
        if kind == "spill"
        else (
            f"hash/tails/partition-{partition_no:04d}/"
            f"segment-{segment_no:06d}.jsonl"
        )
    )
    path = os.path.join(root, relative)
    ensure_directory(os.path.dirname(path))
    entry_count = sum(value.count for value in values.values())
    byte_count = 0
    ordered = sorted(values, key=lambda key: group_key_bytes(key, mode))
    with open(path, "wb") as handle:
        for key in ordered:
            line = _partial_line(key, values[key], mode)
            handle.write(line)
            byte_count += len(line)
    return {
        "segment_no": segment_no,
        "partition_no": partition_no,
        "kind": kind,
        "is_spill": kind == "spill",
        "entry_count": entry_count,
        "group_count": len(values),
        "cumulative_count": cumulative_count,
        "record_bytes": byte_count,
        "first_group_key": (
            group_key_text(ordered[0], mode) if ordered else None
        ),
        "last_group_key": (
            group_key_text(ordered[-1], mode) if ordered else None
        ),
        "relative_path": relative,
    }


def _iter_partial(path: str) -> Iterator[dict]:
    yield from iter_jsonl(path)


def _merge_partial_files(
    root: str,
    inputs: Sequence[dict],
    output_relative: str,
    mode: str,
) -> Tuple[dict, Dict[GroupKey, GroupValue], bytes]:
    path = os.path.join(root, output_relative)
    ensure_directory(os.path.dirname(path))
    sources = [
        _iter_partial(os.path.join(root, item["relative_path"]))
        for item in inputs
    ]
    heap: List[Tuple[bytes, int, Tuple, int, int]] = []

    def advance(source_index: int) -> None:
        try:
            line = next(sources[source_index])
        except StopIteration:
            return
        key = tuple(line["key_parts"])
        heapq.heappush(
            heap,
            (
                group_key_bytes(key, mode),
                source_index,
                key,
                int(line["count"]),
                int(line["amplitude_sum"]),
            ),
        )

    for index in range(len(sources)):
        advance(index)

    merged: Dict[GroupKey, GroupValue] = {}
    byte_count = 0
    with open(path, "wb") as handle:
        while heap:
            key_bytes, source_index, key, count, amplitude_sum = heapq.heappop(
                heap
            )
            advance(source_index)
            while heap and heap[0][0] == key_bytes:
                _, other_source, _, other_count, other_sum = heapq.heappop(heap)
                count += other_count
                amplitude_sum += other_sum
                advance(other_source)
            previous = merged.get(key)
            if previous is None:
                merged[key] = GroupValue(count, amplitude_sum)
            else:
                merged[key] = GroupValue(
                    previous.count + count,
                    previous.amplitude_sum + amplitude_sum,
                )
            line = _partial_line(key, merged[key], mode)
            handle.write(line)
            byte_count += len(line)

    meta = {
        "kind": "merge-temp",
        "entry_count": sum(value.count for value in merged.values()),
        "group_count": len(merged),
        "record_bytes": byte_count,
        "relative_path": output_relative,
        "input_segment_nos": [item["segment_no"] for item in inputs],
        "first_group_key": (
            group_key_text(
                min(merged, key=lambda key: group_key_bytes(key, mode)), mode
            )
            if merged
            else None
        ),
        "last_group_key": (
            group_key_text(
                max(merged, key=lambda key: group_key_bytes(key, mode)), mode
            )
            if merged
            else None
        ),
    }
    return meta, merged, byte_count


def run_hash_aggregation(
    records: List[DetectionRecord],
    spec: AggregationSpec,
    root: str,
) -> HashAggregationResult:
    mode = spec.group_key_mode
    partition_count = spec.memory_budget.hash_partition_count
    bucket_budget = spec.memory_budget.hash_bucket_records
    fan_in = spec.memory_budget.merge_fan_in
    hash_root = os.path.join(root, "hash")
    ensure_directory(hash_root)

    partition_relative = [
        f"hash/partitions/partition-{index + 1:04d}.jsonl"
        for index in range(partition_count)
    ]
    partition_paths = [
        os.path.join(root, relative) for relative in partition_relative
    ]
    partition_routed_records = [0] * partition_count
    partition_routed_bytes = [0] * partition_count
    for path in partition_paths:
        ensure_directory(os.path.dirname(path))
        with open(path, "wb"):
            pass

    landing: Dict[GroupKey, _HashLanding] = {}
    handles: "OrderedDict[int, object]" = OrderedDict()
    max_open_handles = min(partition_count, 128)

    def write_partition(partition_index: int, line: bytes) -> None:
        handle = handles.get(partition_index)
        if handle is None:
            if len(handles) >= max_open_handles:
                _, oldest = handles.popitem(last=False)
                oldest.close()
            handle = open(partition_paths[partition_index], "ab")
            handles[partition_index] = handle
        else:
            handles.move_to_end(partition_index)
        handle.write(line)

    for record in records:
        key = make_group_key(record, mode)
        partition_index = stable_partition(key, mode, partition_count)
        line = json_line(record.to_dict())
        write_partition(partition_index, line)
        partition_routed_records[partition_index] += 1
        partition_routed_bytes[partition_index] += len(line)
        item = landing.setdefault(key, _HashLanding())
        item.routed_records += 1
        item.routed_bytes += len(line)
    for handle in handles.values():
        handle.close()

    all_groups: Dict[GroupKey, GroupValue] = {}
    segment_manifest: List[dict] = []
    partition_ledger: List[dict] = []
    next_segment_no = 1
    compact_counter = 1

    for partition_index, partition_path in enumerate(partition_paths, start=1):
        bucket: Dict[GroupKey, GroupValue] = {}
        bucket_records = 0
        cumulative_count = 0
        spill_metas: List[dict] = []
        tail_meta: Optional[dict] = None
        partition_merge_ledger: List[dict] = []

        def flush_bucket() -> None:
            nonlocal bucket, bucket_records, cumulative_count, next_segment_no
            if not bucket:
                return
            cumulative_count += bucket_records
            meta = _write_partial_segment(
                root,
                partition_index,
                next_segment_no,
                "spill",
                bucket,
                cumulative_count,
                mode,
            )
            next_segment_no += 1
            spill_metas.append(meta)
            for key, value in bucket.items():
                item = landing.setdefault(key, _HashLanding())
                item.spill_records += value.count
                item.spill_bytes += len(_partial_line(key, value, mode))
                item.spill_segments.add(meta["segment_no"])
            bucket = {}
            bucket_records = 0

        for raw in iter_jsonl(partition_path):
            record = DetectionRecord.from_dict(raw)
            key = make_group_key(record, mode)
            if bucket_records >= bucket_budget:
                flush_bucket()
            previous = bucket.get(key)
            if previous is None:
                bucket[key] = GroupValue(1, record.amplitude)
            else:
                bucket[key] = GroupValue(
                    previous.count + 1,
                    previous.amplitude_sum + record.amplitude,
                )
            bucket_records += 1

        if spill_metas:
            if bucket:
                cumulative_count += bucket_records
                tail_meta = _write_partial_segment(
                    root,
                    partition_index,
                    next_segment_no,
                    "tail",
                    bucket,
                    cumulative_count,
                    mode,
                )
                next_segment_no += 1
                for key, value in bucket.items():
                    item = landing.setdefault(key, _HashLanding())
                    item.tail_records += value.count
                    item.tail_bytes += len(_partial_line(key, value, mode))
                    item.tail_segments.add(tail_meta["segment_no"])
                bucket = {}
                bucket_records = 0

            sources: List[dict] = list(spill_metas)
            if tail_meta is not None:
                sources.append(tail_meta)
            merge_pass = 0
            while len(sources) > fan_in:
                merge_pass += 1
                outputs: List[dict] = []
                for offset in range(0, len(sources), fan_in):
                    batch = sources[offset : offset + fan_in]
                    relative = (
                        f"hash/merge/partition-{partition_index:04d}/"
                        f"compact-{compact_counter:06d}.jsonl"
                    )
                    compact_counter += 1
                    meta, _, _ = _merge_partial_files(
                        root, batch, relative, mode
                    )
                    meta["segment_no"] = next_segment_no
                    next_segment_no += 1
                    outputs.append(meta)
                partition_merge_ledger.append(
                    {
                        "pass_no": merge_pass,
                        "input_segment_nos": [
                            item["segment_no"] for item in sources
                        ],
                        "output_segment_nos": [
                            item["segment_no"] for item in outputs
                        ],
                        "input_entries": sum(
                            item["entry_count"] for item in sources
                        ),
                        "output_entries": sum(
                            item["entry_count"] for item in outputs
                        ),
                    }
                )
                sources = outputs

            relative = (
                f"hash/groups/partition-{partition_index:04d}.jsonl"
            )
            final_meta, partition_groups, _ = _merge_partial_files(
                root, sources, relative, mode
            )
            final_meta["segment_no"] = next_segment_no
            next_segment_no += 1
            final_meta["kind"] = "final-groups"
            partition_merge_ledger.append(
                {
                    "pass_no": merge_pass + 1,
                    "input_segment_nos": [
                        item["segment_no"] for item in sources
                    ],
                    "output_segment_nos": [final_meta["segment_no"]],
                    "input_entries": sum(
                        item["entry_count"] for item in sources
                    ),
                    "output_entries": sum(
                        value.count for value in partition_groups.values()
                    ),
                }
            )
            all_groups.update(partition_groups)
        else:
            all_groups.update(bucket)
            partition_groups = bucket

        partition_spill_records = sum(
            item["entry_count"] for item in spill_metas
        )
        partition_spill_bytes = sum(
            item["record_bytes"] for item in spill_metas
        )
        tail_count = tail_meta["entry_count"] if tail_meta else 0
        segment_count = len(spill_metas) + (1 if tail_meta else 0)
        partition_ledger.append(
            {
                "partition_no": partition_index,
                "routed_records": partition_routed_records[
                    partition_index - 1
                ],
                "routed_bytes": partition_routed_bytes[partition_index - 1],
                "spill_chain_length": len(spill_metas),
                "spill_segment_count": len(spill_metas),
                "tail_segment_count": 1 if tail_meta else 0,
                "segment_count": segment_count,
                "spill_records": partition_spill_records,
                "spill_bytes": partition_spill_bytes,
                "tail_records": tail_count,
                "group_count": len(partition_groups),
                "segments": spill_metas + ([tail_meta] if tail_meta else []),
                "merge_ledger": partition_merge_ledger,
            }
        )
        segment_manifest.extend(spill_metas)
        if tail_meta is not None:
            segment_manifest.append(tail_meta)

    landing_payload = []
    for key, values in sorted(
        landing.items(), key=lambda pair: group_key_bytes(pair[0], mode)
    ):
        landing_payload.append(
            {
                "group_key": group_key_text(key, mode),
                "routed_records": values.routed_records,
                "routed_bytes": values.routed_bytes,
                "spill_records": values.spill_records,
                "spill_segments": len(values.spill_segments),
                "spill_bytes": values.spill_bytes,
                "tail_records": values.tail_records,
                "tail_segments": len(values.tail_segments),
                "tail_bytes": values.tail_bytes,
                "total_records_written": values.routed_records
                + values.spill_records
                + values.tail_records,
                "total_bytes_written": values.routed_bytes
                + values.spill_bytes
                + values.tail_bytes,
            }
        )

    groups_payload = group_results_payload(
        all_groups,
        mode,
        source_path=["hash", "groups"],
    )
    write_json(os.path.join(hash_root, "groups.json"), groups_payload)
    write_json(os.path.join(hash_root, "segment_manifest.json"), segment_manifest)
    write_json(os.path.join(hash_root, "partition_ledger.json"), partition_ledger)
    write_json(os.path.join(hash_root, "landing.json"), landing_payload)

    spill_records = sum(
        item["spill_records"] for item in partition_ledger
    )
    spill_bytes = sum(item["spill_bytes"] for item in partition_ledger)
    report = {
        "hash_partition_count": partition_count,
        "hash_bucket_records": bucket_budget,
        "merge_fan_in": fan_in,
        "routed_records": len(records),
        "partition_count": partition_count,
        "spill_chain_total": sum(
            item["spill_chain_length"] for item in partition_ledger
        ),
        "spill_segment_count": sum(
            item["spill_segment_count"] for item in partition_ledger
        ),
        "segment_count": sum(
            item["segment_count"] for item in partition_ledger
        ),
        "spill_records": spill_records,
        "spill_bytes": spill_bytes,
        "tail_records": sum(
            item["tail_records"] for item in partition_ledger
        ),
        "partitions_with_spills": sum(
            1
            for item in partition_ledger
            if item["spill_chain_length"] > 0
        ),
        "partition_ledger": partition_ledger,
        "segment_manifest": segment_manifest,
        "group_count": len(all_groups),
    }
    return HashAggregationResult(
        groups=all_groups,
        report=report,
        segment_manifest=segment_manifest,
        per_group_landing=landing_payload,
    )
