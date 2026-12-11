"""输入数据生成器：产出符合题面形态的本地输入文件。

覆盖的形态：同键连续多次覆盖、键删除后再写入、订阅者跨越数十个版本、
落后/重复/越界/未知订阅者的确认回执。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

DOMAINS = ("lamp", "manhole")
ATTRS = ("dispatch_interval", "timeout_threshold", "report_interval",
         "retry_backoff", "batch_size")
SOURCES = ("ops-console", "auto-policy", "emergency-push")


def generate(root, num_events=300_000, num_keys=5000, num_subs=800,
             num_versions=5000, seed=7):
    rng = random.Random(seed)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)

    keys = [f"{DOMAINS[i % 2]}/{ATTRS[i % 5]}/zone-{i:04d}"
            for i in range(num_keys)]

    snap_keys = rng.sample(keys, int(num_keys * 0.6))
    snapshot = {k: str(rng.randint(1, 600)) for k in snap_keys}

    # (version, key, op, value)
    planned = []

    # 同键连续多次覆盖：热键在相邻版本内被反复重写
    hot = rng.sample(keys, max(1, num_keys // 20))
    for k in hot:
        start = rng.randint(1, max(1, num_versions - 8))
        for j in range(rng.randint(3, 6)):
            planned.append((start + j, k, "set", str(rng.randint(1, 10**6))))

    # 键删除后再写入（墓碑后重写）
    rest_pool = [k for k in keys if k not in set(hot)]
    dr = rng.sample(rest_pool, max(1, num_keys // 25))
    for k in dr:
        v = rng.randint(2, max(2, num_versions - 6))
        planned.append((v, k, "del", None))
        planned.append((v + rng.randint(1, 4), k, "set", str(rng.randint(1, 10**6))))

    # 常规随机事件填满，含少量随机删除
    while len(planned) < num_events:
        k = keys[rng.randrange(num_keys)]
        v = rng.randint(1, num_versions)
        if rng.random() < 0.03:
            planned.append((v, k, "del", None))
        else:
            planned.append((v, k, "set", str(rng.randint(1, 10**6))))
    planned = planned[:num_events]
    planned.sort(key=lambda t: t[0])

    with (root / "publishes.jsonl").open("w", encoding="utf-8") as fh:
        for seq, (v, k, op, value) in enumerate(planned):
            rec = {"version": v, "ltime": 1000 + seq, "key": k, "op": op,
                   "value": value, "source": SOURCES[seq % len(SOURCES)]}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    (root / "snapshot.json").write_text(json.dumps(
        {"base_version": 0, "entries": snapshot}, ensure_ascii=False),
        encoding="utf-8")

    # 订阅者：20% 已收敛，其余滞后 1~80 个版本；拉取位点 >= 已确认版本
    subscribers = []
    for i in range(num_subs):
        r = rng.random()
        if r < 0.2:
            lag = 0
        elif r < 0.5:
            lag = rng.randint(1, 5)
        elif r < 0.9:
            lag = rng.randint(6, 40)
        else:
            lag = rng.randint(41, 80)
        lag = min(lag, num_versions)
        confirmed = num_versions - lag
        position = num_versions if lag == 0 else min(
            num_versions, confirmed + rng.randint(0, lag))
        subscribers.append({"id": f"term-{i:04d}",
                            "confirmed_version": confirmed,
                            "pull_position": position})
    (root / "subscribers.json").write_text(json.dumps(
        {"subscribers": subscribers}, ensure_ascii=False), encoding="utf-8")

    # 确认回执：有效推进、落后、重复、越过最新发布、范围外、未知订阅者
    acks = []
    for s in subscribers:
        sid = s["id"]
        c = s["confirmed_version"]
        for _ in range(rng.randint(0, 5)):
            kind = rng.random()
            if kind < 0.40 and c < num_versions:
                acks.append((sid, rng.randint(c + 1, num_versions)))
            elif kind < 0.60:
                acks.append((sid, rng.randint(max(1, c - 10), max(1, c))))
            elif kind < 0.72:
                acks.append((sid, num_versions + rng.randint(1, 50)))
            elif kind < 0.84:
                acks.append((sid, -rng.randint(1, 5)))
            else:
                acks.append((f"ghost-{rng.randint(0, 999)}",
                             rng.randint(1, num_versions + 10)))
        if rng.random() < 0.3:  # 重复回执
            acks.append((sid, c))
        if rng.random() < 0.3 and c < num_versions:  # 明确追平最新
            acks.append((sid, num_versions))
    max_ltime = 1000 + len(planned)
    ack_recs = [{"subscriber": sid, "ltime": rng.randint(1, max_ltime + 500),
                 "version": v} for sid, v in acks]
    ack_recs.sort(key=lambda r: r["ltime"])
    with (root / "acks.jsonl").open("w", encoding="utf-8") as fh:
        for rec in ack_recs:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    return {"events": len(planned), "keys": num_keys,
            "subscribers": num_subs, "versions": num_versions,
            "acks": len(ack_recs)}
