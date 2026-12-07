#!/usr/bin/env python3
"""启动脚本：读取本地提问文本并输出解析结果，同时落 SQLite。"""

import argparse
import json
import os

from kitchen_qa.pipeline import run_pipeline


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="后厨提问离线解析")
    parser.add_argument(
        "--input",
        default=os.path.join(base_dir, "data", "questions.txt"),
        help="提问文本文件，每行一条",
    )
    parser.add_argument(
        "--data-dir",
        default=os.path.join(base_dir, "data"),
        help="词表/映射规则/步骤目录所在目录",
    )
    parser.add_argument(
        "--db",
        default=os.path.join(base_dir, "artifacts", "kitchen_qa.db"),
        help="SQLite 数据库输出路径",
    )
    parser.add_argument(
        "--out",
        default=os.path.join(base_dir, "artifacts", "last_run.json"),
        help="本次运行 JSON 结果输出路径",
    )
    args = parser.parse_args()

    os.makedirs(os.path.dirname(args.db), exist_ok=True)
    result = run_pipeline(args.data_dir, args.input, args.db)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, sort_keys=True)

    print("运行编号：%s" % result["run_id"])
    print("成功 %d 条，失败 %d 条" % (
        result["success_count"], result["failure_count"]
    ))
    for record in result["records"]:
        if record["status"] == "failure":
            print(
                "[失败] %s#%d %s -> %s %s"
                % (
                    record["qid"],
                    record["segment_index"],
                    record["raw_text"],
                    record["error_code"],
                    record["error_message"],
                )
            )
            continue
        step_ids = [item["step_id"] for item in record["candidate_steps"]]
        print(
            "[成功] %s#%d %s | 类型=%s | 答案=%s | 步骤=%s | 缺槽=%s"
            % (
                record["qid"],
                record["segment_index"],
                record["raw_text"],
                record["question_type"],
                "/".join(record["expected_answer_types"]),
                ",".join(step_ids) if step_ids else "空",
                ",".join(slot["default_kind"] for slot in record["missing_slots"])
                or "无",
            )
        )
    print("完整结果：%s" % args.out)
    print("数据库：%s" % args.db)


if __name__ == "__main__":
    main()
