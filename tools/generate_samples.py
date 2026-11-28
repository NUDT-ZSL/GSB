#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path


INSURANCE_TYPES = ("MEDICAL", "AUTO", "PROPERTY", "LIABILITY")
ACCIDENT_TYPES = ("ILLNESS", "INJURY", "TOTAL_LOSS", "FIRE", "OTHER")
CHANNELS = ("ONLINE", "MOBILE", "AGENT", "HOSPITAL", "BANK")

AMOUNTS = (
    0,
    50_000,
    99_999,
    100_000,
    150_000,
    199_999,
    200_000,
    300_000,
    499_999,
    500_000,
    600_000,
    800_000,
    999_999,
    1_000_000,
    1_500_000,
    3_000_000,
    5_000_000,
    8_000_000,
)

FIXED_CASES = (
    ("MEDICAL", "INJURY", "ONLINE", 1_500_000),
    ("MEDICAL", "ILLNESS", "AGENT", 800_000),
    ("MEDICAL", "ILLNESS", "ONLINE", 150_000),
    ("AUTO", "INJURY", "AGENT", 800_000),
    ("PROPERTY", "FIRE", "BANK", 800_000),
    ("LIABILITY", "OTHER", "HOSPITAL", 700_000),
    ("MEDICAL", "ILLNESS", "HOSPITAL", 150_000),
    ("AUTO", "TOTAL_LOSS", "MOBILE", 99_999),
    ("MEDICAL", "INJURY", "ONLINE", 50_000),
    ("PROPERTY", "FIRE", "HOSPITAL", 30_000),
    ("AUTO", "INJURY", "MOBILE", 5_000_000),
    ("MEDICAL", "INJURY", "BANK", 8_000_000),
    ("LIABILITY", "OTHER", "AGENT", 0),
    ("PROPERTY", "FIRE", "ONLINE", 80_000),
    ("AUTO", "OTHER", "AGENT", 300_000),
    ("MEDICAL", "ILLNESS", "MOBILE", 499_999),
    ("MEDICAL", "ILLNESS", "BANK", 500_000),
    ("AUTO", "TOTAL_LOSS", "ONLINE", 600_000),
    ("LIABILITY", "FIRE", "AGENT", 800_000),
    ("PROPERTY", "FIRE", "AGENT", 300_000),
)


def generate(seed: int, count: int) -> list[dict[str, object]]:
    randomizer = random.Random(seed)
    cases = list(FIXED_CASES)
    while len(cases) < count:
        cases.append(
            (
                randomizer.choice(INSURANCE_TYPES),
                randomizer.choice(ACCIDENT_TYPES),
                randomizer.choice(CHANNELS),
                randomizer.choice(AMOUNTS),
            )
        )
    base = datetime(
        2026, 11, 1, 8, 0, 0, tzinfo=timezone(timedelta(hours=8))
    )
    messages: list[dict[str, object]] = []
    for index, (insurance, accident, channel, amount) in enumerate(
        cases, start=1
    ):
        messages.append(
            {
                "document_id": f"DOC-20261129-{index:04d}",
                "insurance_type": insurance,
                "claim_amount": amount,
                "accident_type": accident,
                "channel": channel,
                "report_time": (
                    base + timedelta(hours=(index - 1) * 2, minutes=index)
                ).isoformat(),
            }
        )
    return messages


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/messages_seed20261129.json"),
    )
    args = parser.parse_args()
    messages = generate(args.seed, args.count)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(messages, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(messages)} messages to {args.output}")


if __name__ == "__main__":
    main()
