"""生成增量批次: 时间戳全部落在既有评估窗口之后, 用于快速路径演示。

用法: python3 scripts/make_incremental_batch.py work/inc_fast.jsonl [--n 200] [--drift]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rec_pipeline.sample_data import _sigmoid


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--n", type=int, default=200)
    parser.add_argument("--seed", type=int, default=99)
    # 落在主样本评估窗口内部 (评估上界 1763456000), 且早于 config.now_ts (1763457600),
    # 默认 100 条按小时排开不会越过当前时刻
    parser.add_argument("--start-ts", type=int, default=1_763_000_000)
    parser.add_argument("--id-prefix", default="inc")
    parser.add_argument("--drift", action="store_true", help="注入强漂移以触发全量重训")
    args = parser.parse_args()

    rng = np.random.default_rng(args.seed)
    categories = ["math", "english", "music", "coding"]
    cat_bias = {"math": -0.4, "english": -1.7, "music": 0.6, "coding": -1.0}
    positions = ["home_banner", "feed_card", "side_bar"]
    pos_bias = {"home_banner": 0.5, "feed_card": 0.0, "side_bar": -0.6}
    seg_bias = {"new": -0.5, "old": 0.4}
    weights = np.array([1.4, 1.1, -0.9, 0.7])
    shift = np.array([1.2, 1.0, -1.0, 0.9]) if args.drift else np.zeros(4)

    lines = []
    for i in range(args.n):
        # 1800 秒间隔, 保证默认 100 条整体落在评估窗口与当前时刻之内
        ts = args.start_ts + i * 1800
        cat = categories[rng.integers(0, 4)]
        seg = "new" if rng.random() < 0.5 else "old"
        pos = positions[rng.integers(0, 3)]
        feats = rng.normal(size=4) + shift
        logit = -1.6 + cat_bias[cat] + pos_bias[pos] + seg_bias[seg] + float(weights @ feats)
        true_p = _sigmoid(logit)
        clicked = int(rng.random() < true_p)
        converted = (
            int(rng.random() < _sigmoid(-2.0 + 0.8 * feats[0])) if clicked else 0
        )
        lines.append(
            json.dumps(
                {
                    "request_id": f"{args.id_prefix}-{i:05d}",
                    "ts": ts,
                    "user_id": f"u-{rng.integers(0, 120):04d}",
                    "user_segment": seg,
                    "category": cat,
                    "position": pos,
                    "clicked": clicked,
                    "converted": converted,
                    "conv_observed": 1,
                    "feat_quality": round(float(feats[0]), 4),
                    "feat_match": round(float(feats[1]), 4),
                    "feat_recency": round(float(feats[2]), 4),
                    "feat_price": round(float(feats[3]), 4),
                    "_true_p_click": round(true_p, 6),
                },
                ensure_ascii=False,
            )
        )
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(json.dumps({"generated": args.out, "n": args.n, "drift": args.drift}))


if __name__ == "__main__":
    main()
