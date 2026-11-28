from __future__ import annotations

import argparse
import json
from typing import Sequence

from generator import generate_receipts
from outbox_db import list_outbox_events, list_receipts, save_receipts
from verifier import deduplicate_receipts, render_receipts_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="从已发送出站事件确定性生成站场回执并写入原始回执表"
    )
    parser.add_argument("--db", default="outbox.db")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--duplicates", type=int, default=0)
    parser.add_argument("--shuffle", action="store_true")
    parser.add_argument(
        "--duplicate-exec-result",
        default=None,
        help="为重复副本写入不同执行结果，用于验证首次结果不被覆盖",
    )
    parser.add_argument(
        "--omit-event-seq",
        type=int,
        action="append",
        default=[],
        help="省略指定事件序号的回执，可重复",
    )
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    sent_events = list_outbox_events(args.db, send_status="已发送")
    receipts = generate_receipts(
        args.seed,
        sent_events,
        duplicate_count=args.duplicates,
        shuffle=args.shuffle,
        omit_event_seqs=args.omit_event_seq,
        duplicate_exec_result=args.duplicate_exec_result,
    )
    inserted = save_receipts(args.db, receipts)
    analysis = deduplicate_receipts(list_receipts(args.db))
    if args.json:
        print(
            json.dumps(
                {
                    "inserted_count": inserted,
                    "deduplication": analysis,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(f"本次写入回执={inserted}")
        print(render_receipts_report(analysis))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
