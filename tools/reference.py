#!/usr/bin/env python3
"""独立加权归约参考实现（纯 Python 标准库，不依赖交付 C 内核）。

严格按 docs/SPEC.md 的口径逐条实现：
  - 半开窗口 [start,end) 按记录起始时刻归属（bisect 定位后做右端点判定）；
  - w = obs_freq * (mismatch ? mismatch_factor : matched_factor)；
  - r = displacement_m * 86400 / span_s；
  - 按文件顺序累加 D_s=Σw、N_s=Σw*r，R=N/D；
  - 标记 all_zero_weight / single_effective / insufficient_coverage。

输出 reference_result.json 与 assignments.jsonl，供 tools/validate.py 逐区段、
逐记录与 C 内核结果比对。
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
from typing import Any


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def flag_set(sum_weight: float, effective: int, min_effective: int) -> list[str]:
    flags: list[str] = []
    if sum_weight <= 0.0:
        flags.append("all_zero_weight")
    if effective == 1:
        flags.append("single_effective")
    if effective < min_effective:
        flags.append("insufficient_coverage")
    return flags


def status_of(flags: list[str]) -> str:
    if "all_zero_weight" in flags:
        return "all_zero_weight"
    if "single_effective" in flags:
        return "single_effective"
    if "insufficient_coverage" in flags:
        return "insufficient_coverage"
    return "published"


def build_reference(root: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    windows_doc = load_json(os.path.join(root, "windows.json"))
    rules = load_json(os.path.join(root, "weight_rules.json"))
    config_path = os.path.join(root, "config.json")
    config = load_json(config_path) if os.path.exists(config_path) else {}

    windows = windows_doc["segments"]
    min_effective = int(rules.get("min_effective_samples", 3))
    matched_factor = float(rules.get("matched_factor", 1.0))
    mismatch_factor = float(rules.get("mismatch_factor", 0.0))

    ordered = sorted(range(len(windows)), key=lambda i: int(windows[i]["start"]))
    sorted_starts = [int(windows[i]["start"]) for i in ordered]

    assigned = [0] * len(windows)
    effective = [0] * len(windows)
    sum_weight = [0.0] * len(windows)
    sum_num = [0.0] * len(windows)
    assignments: list[dict[str, Any]] = []

    record_count = 0
    unassigned = 0
    records_path = os.path.join(root, "records.jsonl")
    with open(records_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            record_count += 1
            timestamp = int(record["start"])
            position = bisect.bisect_right(sorted_starts, timestamp) - 1
            section_index = -1
            if position >= 0:
                candidate = ordered[position]
                if timestamp < int(windows[candidate]["end"]):
                    section_index = candidate

            record_id = record["id"]
            if section_index < 0:
                unassigned += 1
                assignments.append({"id": record_id, "section_id": None})
                continue

            assignments.append({"id": record_id, "section_id": windows[section_index]["id"]})
            assigned[section_index] += 1

            obs_freq = int(record["obs_freq"])
            mismatch = int(record["mismatch"])
            quality = mismatch_factor if mismatch == 1 else matched_factor
            weight = float(obs_freq) * quality
            if weight > 0.0:
                rate = float(record["displacement_m"]) * 86400.0 / float(record["span_s"])
                effective[section_index] += 1
                sum_weight[section_index] += weight
                sum_num[section_index] += weight * rate

    sections_out: list[dict[str, Any]] = []
    for index, window in enumerate(windows):
        flags = flag_set(sum_weight[index], effective[index], min_effective)
        rate = (sum_num[index] / sum_weight[index]) if sum_weight[index] > 0.0 else None
        sections_out.append({
            "index": index,
            "id": window["id"],
            "name": window.get("name", ""),
            "start": int(window["start"]),
            "end": int(window["end"]),
            "assigned_count": assigned[index],
            "effective_count": effective[index],
            "sum_weight": sum_weight[index],
            "sum_weighted_rate": sum_num[index],
            "rate_m_per_day": rate,
            "flags": flags,
            "status": status_of(flags),
        })

    result = {
        "schema": "glacier-section-result-v1",
        "batch_id": config.get("batch_id", os.path.basename(os.path.normpath(root))),
        "kernel": "reference",
        "boundary_rule": "half_open_[start,end)",
        "time_unit": "epoch_seconds",
        "record_count": record_count,
        "assigned_count_total": sum(assigned),
        "unassigned_count": unassigned,
        "min_effective_samples": min_effective,
        "sections": sections_out,
    }
    return result, assignments


def main() -> int:
    parser = argparse.ArgumentParser(description="独立加权归约参考实现")
    parser.add_argument("--root", required=True, help="批次包目录")
    parser.add_argument("--result", default=None, help="参考结果 JSON 输出路径")
    parser.add_argument("--assignments", default=None, help="逐记录归属 JSONL 输出路径")
    args = parser.parse_args()

    result, assignments = build_reference(args.root)
    result_path = args.result or os.path.join(args.root, "reference_result.json")
    with open(result_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    assignments_path = args.assignments or os.path.join(args.root, "assignments.jsonl")
    with open(assignments_path, "w", encoding="utf-8", newline="\n") as handle:
        for row in assignments:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"ok": True, "result": result_path, "assignments": assignments_path,
                      "record_count": result["record_count"],
                      "sections": len(result["sections"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
