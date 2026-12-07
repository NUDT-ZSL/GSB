#!/usr/bin/env python3
"""社区口述史地名沿革整理工具启动脚本。

用法：
  python3 run_batch.py run   [--data data] [--db output/archive.db] [--out output]
  python3 run_batch.py query --prefix 盐仓 [--db output/archive.db]

退出码：0 正常；2 标注样本缺失(E_GOLD_MISSING)；3 标注样本格式不符(E_GOLD_FORMAT)。
"""

import argparse
import json
import sys

from archivist import pipeline


def main():
    parser = argparse.ArgumentParser(description="口述史地名沿革整理工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="按批次运行抽取与归并流程")
    p_run.add_argument("--data", default="data")
    p_run.add_argument("--db", default="output/archive.db")
    p_run.add_argument("--out", default="output")

    p_query = sub.add_parser("query", help="按地名前缀检索沿革档案")
    p_query.add_argument("--prefix", required=True)
    p_query.add_argument("--db", default="output/archive.db")

    args = parser.parse_args()

    if args.command == "run":
        code, summary = pipeline.run_batch(args.data, args.db, args.out)
        print(json.dumps(summary, ensure_ascii=False, indent=2,
                         sort_keys=True))
        if code:
            print("业务错误：%s（事件表等结果已保留）"
                  % summary.get("gold_error", ""), file=sys.stderr)
        return code

    batch_id, matched = pipeline.query_archives(args.db, args.prefix)
    if batch_id is None:
        print("数据库中尚无批次，请先运行 run 子命令", file=sys.stderr)
        return 1
    print("批次 %d，前缀「%s」命中 %d 条沿革档案："
          % (batch_id, args.prefix, len(matched)))
    for a in matched:
        stale = "【依据旧目录判定】" if a.get("stale_directory") else ""
        print("- %s（实体 %s）%s 置信度 %s" % (
            a["canonical_name"], a["entity_id"], stale, a["confidence"]))
        print("  改名链：%s" % " → ".join(a["chain"]))
        for tr in a["transitions"]:
            print("  · %s → %s｜时间：%s｜人物：%s｜置信度 %s" % (
                tr["old_name"], tr["new_name"],
                "、".join(tr["times"]) or "不详",
                "、".join(tr["participants"]),
                tr.get("confidence", "-")))
            for ev in tr["evidence"]:
                print("    证据：%s 第%d句「%s」" % (
                    ev["transcript_id"], ev["sentence_index"], ev["text"]))
        for br in a["breaks"]:
            print("  链中断：%s" % br["description"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
