#!/usr/bin/env python3
"""Independent, standard-library reference oracle for GLZ1 corpora.

This implementation deliberately uses straightforward sorted-sequence and LCP
logic.  It does not share code with the C++ kernel or the corpus generator.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from array import array
from pathlib import Path
from typing import Any

MAGIC = b"GLZ1"


def read_glz(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        header = handle.read(64)
        if len(header) < 48 or header[:4] != MAGIC:
            raise ValueError(f"{path} is not a GLZ1 corpus")
        version, header_size = struct.unpack_from("<HH", header, 4)
        _flags, cutoff = struct.unpack_from("<II", header, 8)
        seed, batch_count, total_codes = struct.unpack_from("<QQQ", header, 16)
        if version != 1 or header_size < 48 or header_size > 4096:
            raise ValueError(f"{path} has unsupported header")
        handle.seek(header_size)
        batches: list[dict[str, Any]] = []
        seen_codes = 0
        for _ in range(batch_count):
            record_header = handle.read(16)
            if len(record_header) != 16:
                raise ValueError("truncated record header")
            batch_id, length, _reserved = struct.unpack("<QII", record_header)
            raw = handle.read(4 * length)
            if len(raw) != 4 * length:
                raise ValueError(f"truncated codes for batch {batch_id}")
            codes = array("I")
            codes.frombytes(raw)
            if sys.byteorder != "little":
                codes.byteswap()
            seen_codes += length

            seen_values: set[int] = set()
            repeated_values: set[int] = set()
            code_sum = 0
            minimum: int | None = None
            maximum: int | None = None
            for code in codes:
                code_sum += code
                minimum = code if minimum is None else min(minimum, code)
                maximum = code if maximum is None else max(maximum, code)
                if code in seen_values:
                    repeated_values.add(code)
                else:
                    seen_values.add(code)

            batches.append(
                {
                    "batch_id": batch_id,
                    "codes": codes,
                    "length": length,
                    "sum": code_sum,
                    "min_code": 0 if minimum is None else minimum,
                    "max_code": 0 if maximum is None else maximum,
                    "distinct_codes": len(seen_values),
                    "duplicate_excess": length - len(seen_values),
                    "duplicate_value_count": len(repeated_values),
                    "prefix4": list(codes[:4]),
                }
            )
    if seen_codes != total_codes:
        raise ValueError("total code count header mismatch")
    return {
        "seed": seed,
        "cutoff": cutoff,
        "batch_count": batch_count,
        "total_codes": total_codes,
        "batches": batches,
    }


def lcp_length(left: array[int], right: array[int]) -> int:
    limit = min(len(left), len(right))
    index = 0
    while index < limit and left[index] == right[index]:
        index += 1
    return index


def state_at(codes: array[int], position: int) -> dict[str, Any]:
    if position >= len(codes):
        return {"state": "end", "code": None}
    return {"state": "code", "code": int(codes[position])}


def conflict_object(
    batch: dict[str, Any], anchor: dict[str, Any], position: int
) -> dict[str, Any] | None:
    batch_state = state_at(batch["codes"], position)
    anchor_state = state_at(anchor["codes"], position)
    if batch_state["state"] == "end" and anchor_state["state"] == "end":
        return None
    if batch_state["state"] == "end":
        kind = "batch_sequence_ended"
    elif anchor_state["state"] == "end":
        kind = "anchor_sequence_ended"
    else:
        kind = "code_mismatch"
    return {
        "kind": kind,
        "first_position_zero_based": position,
        "first_ordinal_one_based": position + 1,
        "batch_state": batch_state["state"],
        "batch_code": batch_state["code"],
        "anchor_batch_id": anchor["batch_id"],
        "anchor_state": anchor_state["state"],
        "anchor_code": anchor_state["code"],
    }


def build_reference(corpus: dict[str, Any], cutoff_override: int | None) -> dict[str, Any]:
    cutoff = cutoff_override if cutoff_override is not None else int(corpus["cutoff"]) or 4
    ordered = sorted(corpus["batches"], key=lambda item: (item["codes"], item["batch_id"]))
    count = len(ordered)
    adjacent_lcp = [
        lcp_length(ordered[i]["codes"], ordered[i + 1]["codes"]) for i in range(count - 1)
    ]

    ranges: list[tuple[int, int]] = []
    start = 0
    for i in range(1, count + 1):
        boundary = i == count
        if not boundary:
            lcp = adjacent_lcp[i - 1]
            shorter = min(ordered[i - 1]["length"], ordered[i]["length"])
            prefix_relation = lcp == shorter
            long_prefix = lcp >= cutoff
            boundary = not prefix_relation and not long_prefix
        if boundary:
            ranges.append((start, i - 1))
            start = i

    batch_accounts: list[dict[str, Any]] = []
    group_accounts: list[dict[str, Any]] = []
    batch_conflicts: list[dict[str, Any]] = []
    batch_conflict_count = 0
    group_conflict_count = 0
    duplicate_sequence_extra = 0

    for group_index, (begin, end) in enumerate(ranges):
        members = ordered[begin : end + 1]
        group_id = f"PF-{group_index + 1:04d}"
        if begin == end:
            group_lcp = members[0]["length"]
        else:
            group_lcp = min(adjacent_lcp[begin : end])

        code_sum = 0
        min_code: int | None = None
        max_code: int | None = None
        distinct_sum = 0
        duplicate_excess_sum = 0
        duplicate_value_sum = 0
        length_min = members[0]["length"]
        length_max = members[0]["length"]
        length_sum = 0
        sequence_keys = {bytes(member["codes"]) for member in members}
        exact_sequence_count = len(sequence_keys)
        duplicate_sequence_extra += len(members) - exact_sequence_count

        state_members: dict[tuple[bool, int], list[int]] = {}
        for member in members:
            code_sum += member["sum"]
            min_code = member["min_code"] if min_code is None else min(min_code, member["min_code"])
            max_code = member["max_code"] if max_code is None else max(max_code, member["max_code"])
            distinct_sum += member["distinct_codes"]
            duplicate_excess_sum += member["duplicate_excess"]
            duplicate_value_sum += member["duplicate_value_count"]
            length_min = min(length_min, member["length"])
            length_max = max(length_max, member["length"])
            length_sum += member["length"]
            state = state_at(member["codes"], group_lcp)
            key = (state["state"] == "end", state["code"] or 0)
            state_members.setdefault(key, []).append(member["batch_id"])

        conflict_present = len(state_members) > 1
        group_conflict: dict[str, Any] | None = None
        if conflict_present:
            group_conflict_count += 1
            sides = []
            involved = []
            for key in sorted(state_members):
                ids = sorted(state_members[key])
                ended, code = key
                sides.append(
                    {
                        "state": "end" if ended else "code",
                        "code": None if ended else code,
                        "batch_ids": ids,
                    }
                )
                involved.extend(ids)
            group_conflict = {
                "position_zero_based": group_lcp,
                "ordinal_one_based": group_lcp + 1,
                "sides": sides,
                "involved_batch_ids": sorted(involved),
            }

        anchor = members[0]
        for rank_offset, member in enumerate(members):
            sort_position = begin + rank_offset + 1
            anchor_lcp = lcp_length(member["codes"], anchor["codes"])
            first_conflict = conflict_object(member, anchor, anchor_lcp)
            if first_conflict is not None:
                batch_conflict_count += 1
                batch_conflicts.append(
                    {
                        "batch_id": member["batch_id"],
                        "batch_label": f"B-{member['batch_id']:06d}",
                        "group_id": group_id,
                        "conflict": first_conflict,
                    }
                )
            group_state = state_at(member["codes"], group_lcp)
            batch_accounts.append(
                {
                    "sort_position": sort_position,
                    "batch_id": member["batch_id"],
                    "batch_label": f"B-{member['batch_id']:06d}",
                    "group_id": group_id,
                    "group_lcp": group_lcp,
                    "length": member["length"],
                    "reductions": {
                        "code_sum": member["sum"],
                        "min_code": member["min_code"],
                        "max_code": member["max_code"],
                        "distinct_codes": member["distinct_codes"],
                        "duplicate_excess": member["duplicate_excess"],
                        "duplicate_value_count": member["duplicate_value_count"],
                    },
                    "lcp_with_group_anchor": anchor_lcp,
                    "first_conflict": first_conflict,
                    "group_common_conflict_position": group_lcp if conflict_present else None,
                    "group_conflict_state": group_state,
                }
            )

        group_accounts.append(
            {
                "group_index": group_index,
                "group_id": group_id,
                "lcp": group_lcp,
                "batch_count": len(members),
                "batch_ids": [member["batch_id"] for member in members],
                "common_prefix": [int(code) for code in anchor["codes"][:group_lcp]],
                "length_min": length_min,
                "length_max": length_max,
                "length_sum": length_sum,
                "reductions": {
                    "code_count": length_sum,
                    "code_sum": code_sum,
                    "min_code": min_code,
                    "max_code": max_code,
                    "within_batch_distinct_code_sum": distinct_sum,
                    "within_batch_duplicate_excess_sum": duplicate_excess_sum,
                    "within_batch_duplicate_value_count_sum": duplicate_value_sum,
                },
                "duplicate_excess": duplicate_excess_sum,
                "exact_sequence_count": exact_sequence_count,
                "duplicate_sequence_extra": len(members) - exact_sequence_count,
                "conflict": group_conflict,
            }
        )

    return {
        "schema": "glaze-prefix-family-canonical/v1",
        "policy": {"name": "lexicographic_prefix_gap_v1", "cutoff": cutoff},
        "corpus": {
            "input_paths": [],
            "batch_count": count,
            "total_codes": corpus["total_codes"],
        },
        "batches": batch_accounts,
        "groups": group_accounts,
        "batch_conflicts": batch_conflicts,
        "summary": {
            "batch_count": count,
            "group_count": len(group_accounts),
            "total_codes": corpus["total_codes"],
            "batch_conflict_count": batch_conflict_count,
            "group_conflict_count": group_conflict_count,
            "duplicate_sequence_extra": duplicate_sequence_extra,
        },
    }


def write_reference_notes(path: Path, result: dict[str, Any], input_name: str) -> None:
    lines = [
        "# 独立参考结论说明",
        "",
        f"- 输入语料：`{input_name}`",
        f"- 内核无关实现：`tools/reference.py`（Python 标准库，朴素排序与逐编码 LCP）",
        f"- 分组策略：`{result['policy']['name']}`，cutoff=`{result['policy']['cutoff']}`",
        f"- 批次总数：{result['summary']['batch_count']}",
        f"- 前缀族组数：{result['summary']['group_count']}",
        f"- 编码总数：{result['summary']['total_codes']}",
        f"- 批次级首个冲突数：{result['summary']['batch_conflict_count']}",
        f"- 组级序号冲突组数：{result['summary']['group_conflict_count']}",
        "",
        "| 分组标识 | 族内 LCP | 批次规模 | 长度分布 | 精确序列数 | 重复批次 | 批次号（规范排序） |",
        "|---|---:|---:|---|---:|---:|---|",
    ]
    for group in result["groups"]:
        ids = ", ".join(map(str, group["batch_ids"]))
        if len(ids) > 180:
            ids = ids[:177] + "..."
        lines.append(
            f"| {group['group_id']} | {group['lcp']} | {group['batch_count']} | "
            f"{group['length_min']}..{group['length_max']}（均值 "
            f"{group['length_sum'] / group['batch_count']:.1f}） | "
            f"{group['exact_sequence_count']} | {group['duplicate_sequence_extra']} | {ids} |"
        )
    lines.extend(
        [
            "",
            "## 判定口径",
            "",
            "1. 序列按 `(编码序列字典序, 批次号)` 稳定排序；同值序列按批次号定位。",
            "2. 相邻序列的 LCP 达到 cutoff，或一条序列是另一条的完整前缀时，属于同一前缀族；",
            "   否则在该相邻位置切组。组标识按规范排序从 `PF-0001` 顺序分配。",
            "3. 组 LCP 为组内所有序列的公共前缀长度，等于规范排序首尾序列的 LCP。",
            "4. 每批次的 `first_conflict` 是它与组内规范锚点（排序首条）的第一个序号差异；",
            "   组级 `conflict` 给出组 LCP 处所有编码状态与涉及批次。",
            "5. 归约包含编码和、最小值、最大值、批内去重数、重复多余次数与重复值个数；",
            "   组统计同时给出精确不同序列数和完全同序列的额外批次数。",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cutoff", type=int, default=None)
    parser.add_argument("--notes-output", type=Path, default=None)
    args = parser.parse_args()

    corpus = read_glz(args.input)
    result = build_reference(corpus, args.cutoff)
    result["corpus"]["input_paths"] = [str(args.input)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    notes_path = args.notes_output or args.output.with_name("reference-notes.md")
    write_reference_notes(notes_path, result, str(args.input))
    print(
        f"reference: {result['summary']['batch_count']} batches, "
        f"{result['summary']['group_count']} groups, {result['summary']['total_codes']} codes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
