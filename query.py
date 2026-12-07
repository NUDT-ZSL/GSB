#!/usr/bin/env python3
"""按问句编号从 SQLite 检索完整判定链路与追问理由。"""

import argparse
import json
import os

from kitchen_qa.storage import connect, fetch_chain, latest_run_id


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="按问句编号检索解析记录")
    parser.add_argument("qid", help="问句编号，如 Q01")
    parser.add_argument(
        "--run-id",
        default=None,
        help="运行编号，缺省取最近一次运行",
    )
    parser.add_argument(
        "--db",
        default=os.path.join(base_dir, "artifacts", "kitchen_qa.db"),
    )
    args = parser.parse_args()

    connection = connect(args.db)
    try:
        run_id = args.run_id or latest_run_id(connection)
        if run_id is None:
            raise SystemExit("数据库中没有任何运行记录")
        chains = fetch_chain(connection, run_id, args.qid)
    finally:
        connection.close()
    if not chains:
        raise SystemExit("运行 %s 中未找到 %s" % (run_id, args.qid))
    print(json.dumps(
        {"run_id": run_id, "qid": args.qid, "chains": chains},
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ))


if __name__ == "__main__":
    main()
