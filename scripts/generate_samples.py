#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from railway_sre.config import load_config, validate_for_startup  # noqa: E402
from railway_sre.samples import generate_sample_stream  # noqa: E402
from railway_sre.util import atomic_write_json  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用固定种子生成可复现请求流")
    parser.add_argument("--root", default=None)
    parser.add_argument("--batch-id", default=None)
    parser.add_argument("--count", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--output", default="data/samples.json")
    parser.add_argument("--inject-fault", action="store_true", help="在检修节点注入漏染色")
    parser.add_argument("--inject-malformed", action="store_true", help="加入非法压测标识样本")
    parser.add_argument("--no-replays", action="store_true")
    args = parser.parse_args(argv)

    config = load_config(args.root)
    validate_for_startup(config)
    stream = generate_sample_stream(
        config.app,
        batch_id=args.batch_id,
        count=args.count,
        seed=args.seed,
        inject_fault=args.inject_fault,
        inject_malformed=args.inject_malformed,
        include_replays=not args.no_replays,
    )
    output = Path(args.output)
    if not output.is_absolute():
        output = config.root / output
    atomic_write_json(output, stream)
    print(
        json.dumps(
            {
                "ok": True,
                "path": str(output),
                "batch_id": stream["batch_id"],
                "seed": stream["seed"],
                "count": stream["count"],
                "stress_requests": stream["stress_requests"],
                "production_requests": stream["production_requests"],
                "malformed_requests": stream["malformed_requests"],
                "replay_requests": stream["replay_requests"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
