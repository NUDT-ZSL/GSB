#!/usr/bin/env python3
"""生成固定种子并发更新序列并对运行中的服务回放，输出裁决摘要与结果文件。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rvs import DEFAULT_SEED  # noqa: E402
from rvs.paths import resolve_port  # noqa: E402
from rvs.replay import format_summary, run_replay  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="固定种子多终端更新序列回放")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--data-dir", default=None, help="sequence/replay_result 输出目录")
    args = parser.parse_args()

    base_url = args.base_url or f"http://127.0.0.1:{resolve_port(args.port)}"
    try:
        result = run_replay(base_url=base_url, seed=args.seed, data_dir=args.data_dir)
    except Exception as exc:  # noqa: BLE001 - 脚本顶层需要明确失败信息
        print(f"[replay] 回放失败: {exc}", file=sys.stderr)
        return 2

    print(format_summary(result))
    summary = result["summary"]
    output_dir = Path(args.data_dir) if args.data_dir else PROJECT_ROOT / "data"
    print(f"[replay] 序列脚本: {output_dir / 'sequence.json'}")
    print(f"[replay] 逐请求记录与摘要: {output_dir / 'replay_result.json'}")
    return 0 if summary["replayDeterministicAgainstSeed"] and summary["finalContentConsistent"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
