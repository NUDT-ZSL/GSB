#!/usr/bin/env python3
"""固定种子并发更新序列生成脚本（无需启动服务、无需网络）。

产出 ``data/sequence.json``：包含按逻辑时刻交错的多终端更新/拉取步骤，
以及生成器用内置 CAS 模型推演的预期裁决。相同 ``--seed`` 产出逐字节一致。

示例::

    python3 scripts/generate_sequence.py --seed 20261205
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rvs import DEFAULT_SEED, SEQUENCE_FILENAME  # noqa: E402
from rvs.paths import resolve_data_dir  # noqa: E402
from rvs.seed import generate_sequence, sequence_verdict_signature  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="生成固定种子多终端并发更新序列")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args()

    data_dir = resolve_data_dir(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    sequence = generate_sequence(args.seed)
    target = data_dir / SEQUENCE_FILENAME
    target.write_text(json.dumps(sequence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    signature = sequence_verdict_signature(sequence)
    counts = Counter((item["kind"], item["httpStatus"]) for item in signature)
    print(f"[sequence] seed={args.seed} 步骤数={sequence['stepCount']} 裁决条目={len(signature)}")
    for key in sorted(counts):
        print(f"  {key[0]:<8} HTTP {key[1]}: {counts[key]}")
    final_versions: dict[str, int] = {}
    for step in sequence["steps"]:
        final_versions[step["objectId"]] = step["expected"]["serverVersionAfter"]
    print(f"[sequence] 预期最终版本: {json.dumps(final_versions, ensure_ascii=False)}")
    print(f"[sequence] 已写出 {target}")
    print("[sequence] 回放: python3 scripts/run_replay.py --seed " + str(args.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
