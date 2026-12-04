#!/usr/bin/env python3
"""Standalone fixed-seed generator entry point.

Thin CLI wrapper around :func:`rescue.generator.generate_dataset` that lets
the task parameters be passed directly instead of editing the JSON config.
Stdlib only.

Examples:
  python3 scripts/generate_trace.py --seed 42 --loss-rate 0.20 \
      --reorder-depth 5 --out-dir data/generated_seed42
  python3 scripts/generate_trace.py --config configs/default.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from rescue.config import load_config  # noqa: E402
from rescue.generator import generate_dataset  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate fixed-seed rescue UDP send records and network event truth."
    )
    parser.add_argument("--config", default=str(REPO_ROOT / "configs" / "default.json"),
                        help="base JSON config (defaults are overridden by explicit flags)")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--num-packets", type=int, default=None)
    parser.add_argument("--start-seq", type=int, default=None)
    parser.add_argument("--loss-rate", type=float, default=None,
                        help="per-packet injected loss probability")
    parser.add_argument("--reorder-depth", type=int, default=None,
                        help="maximum reorder displacement in send-interval units")
    parser.add_argument("--dup-rate", type=float, default=None,
                        help="probability that an arrived packet gets a duplicate copy")
    parser.add_argument("--window-w", type=int, default=None)
    parser.add_argument("--timeout-ms", type=int, default=None)
    parser.add_argument("--max-timeouts", type=int, default=None)
    parser.add_argument("--out-dir", default=None,
                        help="directory for send_records.jsonl / network_events.jsonl / "
                             "truth_summary.json (default: data/generated)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    overrides = {
        "seed": args.seed,
        "num_packets": args.num_packets,
        "start_seq": args.start_seq,
        "loss_rate": args.loss_rate,
        "reorder_depth": args.reorder_depth,
        "dup_rate": args.dup_rate,
        "window_w": args.window_w,
        "timeout_ms": args.timeout_ms,
        "max_timeouts": args.max_timeouts,
    }
    for key, value in overrides.items():
        if value is not None:
            cfg[key] = value

    out_dir = Path(args.out_dir) if args.out_dir else REPO_ROOT / "data" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    truth = generate_dataset(
        cfg,
        out_dir / "send_records.jsonl",
        out_dir / "network_events.jsonl",
        out_dir / "truth_summary.json",
    )
    print(json.dumps({
        "out_dir": str(out_dir),
        "seed": cfg["seed"],
        "loss_rate": cfg["loss_rate"],
        "reorder_depth": cfg["reorder_depth"],
        "send_records": truth["num_send_records"],
        "network_events": truth["num_network_events"],
        "lost_seqs": len(truth["lost_seqs"]),
        "duplicate_seqs": len(truth["duplicate_seqs"]),
        "max_reorder_overtake": truth["max_reorder_overtake"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
