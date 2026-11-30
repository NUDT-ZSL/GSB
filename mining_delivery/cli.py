"""Command-line interface for the delivery kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .inputs import parse_input_files
from .kernel import DeliveryKernel


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_parser(default_root: Path) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="复核矿山告警分区的批量投递、重复归因与至少一次语义"
    )
    parser.add_argument(
        "--messages",
        default=str(default_root / "samples" / "messages.json"),
        help="分区消息流 JSON 文件",
    )
    parser.add_argument(
        "--events",
        default=str(default_root / "samples" / "events.json"),
        help="消费者批量拉取、确认与重平衡事件 JSON 文件",
    )
    parser.add_argument(
        "--output-dir",
        default=str(default_root / "artifacts" / "delivery_report"),
        help="报告输出目录",
    )
    parser.add_argument(
        "--fail-on-semantic-error",
        action="store_true",
        help="至少一次核验失败时返回码为 2",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    default_root = Path(__file__).resolve().parent.parent
    args = build_parser(default_root).parse_args(argv)

    try:
        dataset = parse_input_files(args.messages, args.events)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"输入读取失败: {exc}", file=sys.stderr)
        return 2

    report = DeliveryKernel(dataset).run()
    output_dir = Path(args.output_dir)
    _write_json(output_dir / "report.json", report)
    _write_json(
        output_dir / "duplicate_messages.json",
        {
            "schema_version": 1,
            "count": len(report["duplicate_messages"]),
            "items": report["duplicate_messages"],
        },
    )
    _write_json(output_dir / "offset_progress.json", {
        "schema_version": 1,
        "sequence": report["offset_progress_sequence"],
        "details": report["offset_progress_details"],
    })
    _write_json(output_dir / "at_least_once.json", report["at_least_once"])

    summary = report["summary"]
    print(
        "有效消息ID={effective} 重复到达={duplicate} 丢失={lost} "
        "归因[确认丢失={ack_lost},重平衡={rebalance},待核查={manual}]".format(
            effective=summary["effective_message_id_count"],
            duplicate=summary["duplicate_arrival_count"],
            lost=summary["lost_message_id_count"],
            ack_lost=summary["attribution_counts"]["ack_lost"],
            rebalance=summary["attribution_counts"]["rebalance"],
            manual=summary["attribution_counts"]["manual_review"],
        )
    )
    print(
        "至少一次核验={status} 禁止越过未确认前缀断言={assertion} 输出目录={path}".format(
            status=summary["at_least_once_status"],
            assertion=(
                "PASS"
                if report["at_least_once"]["assertion"]["passed"]
                else "FAIL"
            ),
            path=output_dir.resolve(),
        )
    )

    if args.fail_on_semantic_error and summary["at_least_once_status"] != "pass":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
