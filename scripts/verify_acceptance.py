#!/usr/bin/env python3
"""Standalone acceptance check for the mortise-tenon archive tool.

Runs the CLI in a temporary directory, so it does not modify the repository's
default output or SQLite database. Uses only the Python standard library.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "mortise_archive.py"
RECORD_DIR = ROOT / "data" / "records"


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LAUNCHER), *arguments],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def candidate(candidates_doc: dict, record_id: str, sentence_index: int, ordinal: int) -> dict:
    record = next(item for item in candidates_doc["records"] if item["record_id"] == record_id)
    return next(
        item
        for item in record["candidates"]
        if item["sentence_index"] == sentence_index
        and item["candidate_ordinal_in_sentence"] == ordinal
    )


def main() -> int:
    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        status = "PASS" if condition else "FAIL"
        print(f"[{status}] {message}")
        if not condition:
            failures.append(message)

    with tempfile.TemporaryDirectory(prefix="mortise-acceptance-") as temporary:
        temp = Path(temporary)
        first_output = temp / "out1"
        second_output = temp / "out2"
        third_output = temp / "out3"
        database = temp / "acceptance.db"

        print("1) 首次处理固定记录目录")
        first = run_cli(
            "process",
            str(RECORD_DIR),
            "--data-dir",
            str(ROOT / "data"),
            "--output-dir",
            str(first_output),
            "--db",
            str(database),
        )
        check("榫卯工序归档处理完成" in first.stdout, "CLI process 正常退出并输出摘要")

        quality = load_json(first_output / "quality_stats.json")
        rule = quality["rule_based"]
        correction = quality["low_confidence_annotation_correction"]
        check(quality["sample_total"] == 21, f"人工样本总数为 21（实际 {quality['sample_total']}）")
        check(rule["decided_samples"] == 17 and rule["correct_samples"] == 17, "17 条自动判定样本全部正确")
        check(rule["selection_accuracy"] == 1.0 and not quality["wrong_selections"], "规则选择准确率 100% 且无误选")
        check(
            correction["annotated_low_confidence_items"] == 4
            and correction["corrected_by_annotations"] == 4
            and correction["correction_rate"] == 1.0,
            "4 条低置信样本均被人工标注纠正，纠正率 100%",
        )

        summary = load_json(first_output / "run_summary.json")
        check(summary["dependency_validation_error_count"] == 0, "所有句子依赖树通过单根可达校验")
        check(summary["candidate_count"] == 26, f"共抽取 26 个术语候选（实际 {summary['candidate_count']}）")

        print("2) 同一术语跨备料/成型工序分化")
        candidates = load_json(first_output / "candidates.json")
        pao_prep = candidate(candidates, "ZM-2026-001", 8, 0)
        pao_shape = candidate(candidates, "ZM-2026-002", 8, 0)
        cuo_prep = candidate(candidates, "ZM-2026-001", 9, 0)
        cuo_shape = candidate(candidates, "ZM-2026-002", 9, 0)
        check(pao_prep["process_name"] == "备料" and pao_prep["auto_selected_sense_id"] == "pao-prep-flat", "备料「刨」-> pao-prep-flat")
        check(pao_shape["process_name"] == "成型" and pao_shape["auto_selected_sense_id"] == "pao-shaping-shoulder", "成型「刨」-> pao-shaping-shoulder")
        check(cuo_prep["auto_selected_sense_id"] == "cuo-prep-end", "备料「锉」-> cuo-prep-end")
        check(cuo_shape["auto_selected_sense_id"] == "cuo-shaping-fit", "成型「锉」-> cuo-shaping-fit")

        archive_first = load_json(first_output / "archive.json")
        check(archive_first["step_count"] == 22, f"首次归档 22 个已选步骤（实际 {archive_first['step_count']}）")
        for record in archive_first["records"]:
            keys = [(step["process_order"], step["sentence_index"], step["start"]) for step in record["steps"]]
            check(keys == sorted(keys), f"{record['record_id']} 步骤按工序和原文顺序稳定排列")
            break

        print("3) 教师确认低置信项并保留留痕")
        review_queue = load_json(first_output / "review_queue.json")
        target = next(
            review
            for review in review_queue["reviews"]
            if review["record_id"] == "ZM-2026-005"
            and review["sentence_index"] == 6
            and review["term"] == "刨"
        )
        confirm = run_cli(
            "confirm",
            target["review_uid"],
            "--sense",
            "pao-prep-flat",
            "--db",
            str(database),
            "--by",
            "acceptance-script",
            "--note",
            "验收脚本确认",
        )
        check("已确认 刨 -> pao-prep-flat" in confirm.stdout, "confirm 命令写入教师结论")

        connection = sqlite3.connect(database)
        log_count = connection.execute("SELECT COUNT(*) FROM confirmation_log").fetchone()[0]
        connection.close()
        check(log_count == 1, "confirmation_log 保留一次操作留痕")

        print("4) 重跑同一批记录，验证沿用与归档稳定")
        second = run_cli(
            "process",
            str(RECORD_DIR),
            "--data-dir",
            str(ROOT / "data"),
            "--output-dir",
            str(second_output),
            "--db",
            str(database),
        )
        check("当前待复核: 3" in second.stdout, "已确认项不再进入待复核清单，剩余 3 条")

        second_reviews = load_json(second_output / "review_queue.json")
        check(second_reviews["review_count"] == 3, "第二次 review_queue 仅含 3 条开放复核")
        second_candidates = load_json(second_output / "candidates.json")
        confirmed_candidate = candidate(second_candidates, "ZM-2026-005", 6, 0)
        check(
            confirmed_candidate["selected_sense_id"] == "pao-prep-flat"
            and confirmed_candidate["decision_source"] == "teacher_confirmed",
            "重跑后沿用教师确认义项",
        )
        archive_second = load_json(second_output / "archive.json")
        check(archive_second["step_count"] == 23, "确认项回填后归档步骤从 22 增至 23")
        first_identity = {
            step["step_id"]: (step["sense_id"], step["process_name"], step["backfilled_sentence"])
            for step in archive_first["steps"]
        }
        second_identity = {
            step["step_id"]: (step["sense_id"], step["process_name"], step["backfilled_sentence"])
            for step in archive_second["steps"]
        }
        check(
            all(second_identity.get(step_id) == value for step_id, value in first_identity.items()),
            "新增确认步骤不改变原有步骤 ID、义项、工序和回填内容",
        )

        third = run_cli(
            "process",
            str(RECORD_DIR),
            "--data-dir",
            str(ROOT / "data"),
            "--output-dir",
            str(third_output),
            "--db",
            str(database),
        )
        check("当前待复核: 3" in third.stdout, "第三次重跑仍沿用确认结论且待复核为 3")
        archive_third = load_json(third_output / "archive.json")
        second_order = {
            step["step_id"]: (step["sense_id"], step["sequence"], step["process_name"], step["backfilled_sentence"])
            for step in archive_second["steps"]
        }
        third_order = {
            step["step_id"]: (step["sense_id"], step["sequence"], step["process_name"], step["backfilled_sentence"])
            for step in archive_third["steps"]
        }
        check(second_order == third_order, "确认状态下重复处理，归档步骤和顺序完全稳定")

        final_quality = load_json(second_output / "quality_stats.json")
        final_rule = final_quality["rule_based"]
        final_confirmed = final_quality["after_teacher_confirmation"]
        check(final_rule["selection_accuracy"] == 1.0, "原始规则质量统计仍保持 100% 自动判定准确率")
        check(final_confirmed["correct_samples"] == 18 and final_confirmed["selection_accuracy"] == 1.0, "纳入确认后 18 条已决样本全部正确")

    if failures:
        print(f"\n验收失败：{len(failures)} 项")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("\n全部验收检查通过：切分对齐、依存单根、跨工序分化、样本统计、复核沿用与归档稳定。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
