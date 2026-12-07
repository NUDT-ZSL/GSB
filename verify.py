#!/usr/bin/env python3
"""验收核对：人工标注一致率、缺失槽位、隔离错误码与重跑逐字段一致。"""

import argparse
import json
import os
import tempfile

from kitchen_qa.pipeline import run_pipeline


def _stable_view(records):
    """剔除运行期字段后按固定键序序列化，用于重跑逐字段一致性比较。"""
    allowed = [
        "qid",
        "segment_index",
        "raw_text",
        "status",
        "error_code",
        "error_message",
        "tokens",
        "dependency_tree",
        "focus_paths",
        "question_type",
        "type_evidences",
        "type_conflict",
        "predicate_args",
        "expected_answer_types",
        "answer_type_candidates",
        "answer_conflict",
        "missing_slots",
        "candidate_steps",
        "no_match_reason",
    ]
    trimmed = [
        {key: record.get(key) for key in allowed} for record in records
    ]
    return json.dumps(trimmed, ensure_ascii=False, sort_keys=True)


def _expectations(samples):
    expected = {}
    for sample in samples:
        qid = sample["qid"]
        if "segments" in sample:
            expected[qid] = [
                {
                    "segment_index": segment["segment_index"],
                    "question_type": segment["question_type"],
                    "expected_answer_types": segment["expected_answer_types"],
                    "missing_slot_kinds": segment["missing_slot_kinds"],
                    "error_code": None,
                }
                for segment in sample["segments"]
            ]
        else:
            expected[qid] = [
                {
                    "segment_index": 1,
                    "question_type": sample.get("question_type"),
                    "expected_answer_types": sample.get("expected_answer_types", []),
                    "missing_slot_kinds": sample.get("missing_slot_kinds", []),
                    "error_code": sample.get("error_code"),
                }
            ]
    return expected


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="验收核对脚本")
    parser.add_argument(
        "--data-dir", default=os.path.join(base_dir, "data")
    )
    parser.add_argument(
        "--input", default=os.path.join(base_dir, "data", "questions.txt")
    )
    parser.add_argument(
        "--db", default=os.path.join(base_dir, "artifacts", "verify.db")
    )
    args = parser.parse_args()
    verify_db = os.path.join(
        tempfile.mkdtemp(prefix="kitchen_qa_verify_"), "verify.db"
    )

    with open(
        os.path.join(args.data_dir, "samples.json"), encoding="utf-8"
    ) as handle:
        samples = json.load(handle)
    expected = _expectations(samples)

    first = run_pipeline(
        args.data_dir, args.input, verify_db, run_id="verify-run-1"
    )
    second = run_pipeline(
        args.data_dir, args.input, verify_db, run_id="verify-run-2"
    )

    failures = []
    checked = 0
    records_by_qid = {}
    for record in first["records"]:
        records_by_qid.setdefault(record["qid"], []).append(record)

    for qid, segments in expected.items():
        actual_segments = records_by_qid.get(qid, [])
        if len(actual_segments) != len(segments):
            failures.append(
                "%s 分句数不一致：期望 %d，实际 %d"
                % (qid, len(segments), len(actual_segments))
            )
            continue
        for expect, actual in zip(segments, actual_segments):
            checked += 1
            if expect["error_code"]:
                if actual["error_code"] != expect["error_code"]:
                    failures.append(
                        "%s#%d 错误码不一致：期望 %s，实际 %s"
                        % (
                            qid,
                            expect["segment_index"],
                            expect["error_code"],
                            actual["error_code"],
                        )
                    )
                continue
            if actual["status"] != "success":
                failures.append(
                    "%s#%d 期望成功但实际失败：%s"
                    % (qid, expect["segment_index"], actual["error_code"])
                )
                continue
            if actual["question_type"] != expect["question_type"]:
                failures.append(
                    "%s#%d 问句类型不一致：期望 %s，实际 %s"
                    % (
                            qid,
                            expect["segment_index"],
                            expect["question_type"],
                            actual["question_type"],
                        )
                )
            if sorted(actual["expected_answer_types"]) != sorted(
                expect["expected_answer_types"]
            ):
                failures.append(
                    "%s#%d 期望答案类型不一致：期望 %s，实际 %s"
                    % (
                        qid,
                        expect["segment_index"],
                        expect["expected_answer_types"],
                        actual["expected_answer_types"],
                    )
                )
            actual_kinds = sorted(
                slot["default_kind"] for slot in actual["missing_slots"]
            )
            if actual_kinds != sorted(expect["missing_slot_kinds"]):
                failures.append(
                    "%s#%d 缺失槽位缺省种类不一致：期望 %s，实际 %s"
                    % (
                        qid,
                        expect["segment_index"],
                        expect["missing_slot_kinds"],
                        actual_kinds,
                    )
                )

    if _stable_view(first["records"]) != _stable_view(second["records"]):
        failures.append("两次运行逐字段结果不一致")

    total = len(first["records"])
    print("核对样本片段数：%d" % checked)
    print("数据库记录条数：%d（成功 %d / 失败 %d）" % (
        total, first["success_count"], first["failure_count"]
    ))
    if failures:
        print("验收未通过：")
        for item in failures:
            print(" - " + item)
        raise SystemExit(1)
    print("问句类型、期望答案类型、缺失槽位与错误码全部一致")
    print("重跑逐字段一致性检查通过")
    print("一致率：100%%（%d/%d）" % (checked, checked))


if __name__ == "__main__":
    main()
