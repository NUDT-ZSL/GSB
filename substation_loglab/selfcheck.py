"""已知答案自检：覆盖注入异常、误报、模板分合边界、人工计数与逐字节复跑。"""

import hashlib
import json
import os

from . import pipeline

REPRODUCIBLE_FILES = [
    "sample.log",
    "injection_manifest.json",
    "templates.json",
    "frequency_stats.json",
    "bursts.json",
    "anomaly_sequences.json",
    "parse_errors.json",
]


def _hash_files(out_dir):
    digest = {}
    for name in REPRODUCIBLE_FILES:
        path = os.path.join(out_dir, name)
        with open(path, "rb") as handle:
            digest[name] = hashlib.sha256(handle.read()).hexdigest()
    return digest


def run_self_check(seed, count, out_dir, burst_count=None):
    first = pipeline.run(seed, count, out_dir, burst_count=burst_count)
    first_hash = _hash_files(out_dir)
    second = pipeline.run(seed, count, out_dir, burst_count=burst_count)
    second_hash = _hash_files(out_dir)

    with open(first["paths"]["manifest"], encoding="utf-8") as handle:
        manifest = json.load(handle)

    checks = []

    def check(name, ok, detail):
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    # 1. 坏行逐字段定位
    bad_fields = [error["field"] for error in first["errors"]]
    expected_fields = [item["field"]
                       for item in manifest["expected_bad_lines"]]
    check("parse_errors_located", bad_fields == expected_fields,
          f"实际字段={bad_fields} 期望={expected_fields}")

    # 2. 注入异常全部被异常序列覆盖
    injected_lines = set(manifest["burst"]["event_lines"])
    injected_ids = {f"E{line_no:06d}" for line_no in injected_lines}
    sequence_ids = set()
    for sequence in first["sequences"]:
        sequence_ids.update(sequence["event_ids"])
    covered = injected_ids & sequence_ids
    check("injected_burst_covered", covered == injected_ids,
          f"注入 {len(injected_ids)} 条，覆盖 {len(covered)} 条")

    # 3. 误报检查：序列内不得只含巡检模板，且至少包含一个突变锚点模板
    false_alarms = []
    burst_templates = {burst["template_id"] for burst in first["bursts"]}
    merge_by_event = {
        item["event_id"]: item["template_id"]
        for item in first["merge_evidence"]
    }
    for sequence in first["sequences"]:
        member_templates = {
            merge_by_event[event_id] for event_id in sequence["event_ids"]
        }
        if not (member_templates & burst_templates):
            false_alarms.append(sequence["sequence_id"])
    check("no_false_alarm_sequence", not false_alarms,
          f"无锚点模板的序列={false_alarms}")

    # 4. 同概念双措辞合并、不同概念拆分
    event_concept = {
        event["event_id"]: event["_concept_id"] for event in first["events"]
    }
    event_template = {
        event_id: merge_by_event[event_id]
        for event_id in merge_by_event
    }
    boundary_ok = True
    boundary_detail = []
    for pair in manifest["boundary_pairs"]:
        pair_events = [
            event for event in first["events"]
            if event["message"] in pair["messages"]
        ]
        if len(pair_events) != 2:
            boundary_ok = False
            boundary_detail.append(f"{pair['concept_id']} 消息未找齐")
            continue
        same_template = (
            event_template[pair_events[0]["event_id"]]
            == event_template[pair_events[1]["event_id"]]
        )
        same_concept = (
            event_concept[pair_events[0]["event_id"]]
            == event_concept[pair_events[1]["event_id"]]
        )
        if not (same_template and same_concept):
            boundary_ok = False
            boundary_detail.append(f"{pair['concept_id']} 双措辞未合并")
    check("boundary_same_concept_merged", boundary_ok,
          "; ".join(boundary_detail) or "全部同概念消息对已合并")

    split_pairs = [
        split for split in first["split_records"]
        if {split["event_concept"], split["template_concept"]}
        == {"oil_temp_high", "oil_sensor_drift"}
    ]
    check("boundary_different_concept_split", len(split_pairs) >= 1,
          f"油温高/传感器漂移歧义拆分记录 {len(split_pairs)} 条")

    # 5. 人工计数核对：事件总数与模板成员数之和一致
    member_sum = sum(
        len(template["member_event_ids"]) for template in first["templates"])
    check("manual_count_consistent",
          member_sum == len(first["events"])
          and member_sum + len(first["errors"]) == manifest["requested_count"],
          f"模板成员合计={member_sum}，解析事件={len(first['events'])}，"
          f"坏行={len(first['errors'])}")

    # 6. 同种子同参数逐字节一致
    check("byte_identical_rerun", first_hash == second_hash,
          f"哈希比对={first_hash == second_hash}")

    passed = all(item["passed"] for item in checks)
    return {
        "passed": passed,
        "seed": seed,
        "count": count,
        "checks": checks,
        "file_sha256": first_hash,
        "summary": first["meta"],
    }
