"""人工构造曝光日志。

生成过程显式使用 sigmoid(logit) 作为已知点击概率, 并写入 _true_p_click 字段
(流水线不会读取该字段, 仅用于验收核对)。特征与标签强相关, 保证逻辑回归可学;
评估时段加入温和分布漂移, 使独立校准集上的 PAV 校准在评估段也体现 Brier 收益。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + np.exp(-x))


def generate_sample_log(
    out_path: str | Path,
    *,
    n: int = 900,
    seed: int = 7,
    inject_errors: bool = True,
    base_ts: int = 1_760_000_000,
    now_ts: int | None = None,
) -> Path:
    rng = np.random.default_rng(seed)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 参考当前时刻取数据末尾之后 10 天, 保证合法事件都不被判为未来时间戳;
    # 注入的未来记录再额外加 10 天
    if now_ts is None:
        now_ts = base_ts + n * 3600 + 10 * 86_400

    categories = ["math", "english", "music", "coding"]
    # 类目间点击率差异悬殊: 类目偏置从 -1.7 到 +0.6
    cat_bias = {"math": -0.4, "english": -1.7, "music": 0.6, "coding": -1.0}
    segments = ["new", "old"]
    positions = ["home_banner", "feed_card", "side_bar"]
    pos_bias = {"home_banner": 0.5, "feed_card": 0.0, "side_bar": -0.6}
    seg_bias = {"new": -0.5, "old": 0.4}
    weights = np.array([1.4, 1.1, -0.9, 0.7])

    lines: list[str] = []
    for i in range(n):
        ts = base_ts + int(i * 3600)  # 每小时一条, 严格按请求时间堆积
        cat = categories[rng.integers(0, len(categories))]
        seg = segments[rng.integers(0, 2)]
        pos = positions[rng.integers(0, 3)]
        feats = rng.normal(size=4)

        # 评估时段 (后 20%) 温和特征均值漂移, 制造校准压力:
        # 强度刻意控制在先验漂移可检出、但独立集 PAV 仍能降低 Brier 的区间
        drift = 1.0 if i >= int(n * 0.8) else 0.0
        feats = feats + drift * np.array([0.2, 0.15, -0.1, 0.1])

        logit = (
            -1.6
            + cat_bias[cat]
            + pos_bias[pos]
            + seg_bias[seg]
            + float(weights @ feats)
        )
        true_p = _sigmoid(logit)
        clicked = int(rng.random() < true_p)

        converted = None
        conv_observed = 1
        if clicked:
            # 转化稀疏: 点击中约 12% 转化
            converted = int(rng.random() < _sigmoid(-2.0 + 0.8 * feats[0]))
            if inject_errors and rng.random() < 0.05:
                # 点击到转化的缺失观测
                conv_observed = 0
                converted = None

        rec = {
            "request_id": f"req-{i:05d}",
            "ts": ts,
            "user_id": f"u-{rng.integers(0, max(60, n // 12)):04d}",
            "user_segment": seg,
            "category": cat,
            "position": pos,
            "clicked": clicked,
            "converted": converted,
            "conv_observed": conv_observed,
            "feat_quality": round(float(feats[0]), 4),
            "feat_match": round(float(feats[1]), 4),
            "feat_recency": round(float(feats[2]), 4),
            "feat_price": round(float(feats[3]), 4),
            "_true_p_click": round(true_p, 6),
        }
        lines.append(json.dumps(rec, ensure_ascii=False))

    if inject_errors:
        # 非数值时间戳
        lines.append(json.dumps({**json.loads(lines[10]), "request_id": "bad-ts", "ts": "soon"}))
        # 未来时间戳
        lines.append(
            json.dumps(
                {**json.loads(lines[11]), "request_id": "future-1",
                 "ts": now_ts + 10 * 86_400}
            )
        )
        # 重复请求键
        dup = json.loads(lines[20])
        dup["ts"] = dup["ts"] + 5
        lines.append(json.dumps(dup))
        # 缺失特征
        miss = json.loads(lines[30])
        miss["request_id"] = "miss-feat"
        miss["feat_match"] = None
        lines.append(json.dumps(miss))
        # 坏标签
        bad_label = json.loads(lines[40])
        bad_label["request_id"] = "bad-label"
        bad_label["clicked"] = 2
        lines.append(json.dumps(bad_label))
        # 非 JSON 行
        lines.append("{not a json line")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
