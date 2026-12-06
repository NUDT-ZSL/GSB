"""业务要求 7：固定种子的确定性事件生成器。

同一配置下事件顺序、窗口切分与真值占用完全可复现；
真值匹配状态与真值节点占用仅供对照，由引擎在生成时一次性算出。
"""
from __future__ import annotations

import json
import os
import random

from .catalog import KNOWN_CODECS, RESOLUTION_TIERS, TIER_BITRATE_KBPS, load_catalog
from .engine import run_full


def generate_events(config):
    """按固定种子生成会话上下线、链路带宽波动与节点可服务时段变化。"""
    rng = random.Random(config["seed"])
    span = config["time_span"]
    nodes = []
    for idx in range(config["num_nodes"]):
        codecs = sorted(rng.sample(KNOWN_CODECS, rng.randint(2, len(KNOWN_CODECS))))
        max_tier = RESOLUTION_TIERS[rng.randint(1, len(RESOLUTION_TIERS) - 1)]
        windows = []
        cursor = 0
        for _ in range(rng.randint(1, 2)):
            start = cursor + rng.randint(0, span // 6)
            end = min(span, start + rng.randint(span // 3, span))
            if end > start:
                windows.append({"start": start, "end": end})
            cursor = end
        if not windows:
            windows = [{"start": 0, "end": span}]
        nodes.append({
            "node_id": "node-%02d" % idx,
            "codecs": codecs,
            "max_resolution_tier": max_tier,
            "uplink_bandwidth_kbps": rng.choice([10000, 20000, 30000, 40000]),
            "max_sessions": rng.randint(3, 10),
            "encryption_supported": rng.random() < 0.7,
            "hop_distance": rng.randint(1, 4),
            "service_windows": windows,
        })
    sessions = []
    for idx in range(config["num_sessions"]):
        tier = RESOLUTION_TIERS[rng.randint(0, len(RESOLUTION_TIERS) - 2)]
        start = rng.randint(0, span - 10)
        sessions.append({
            "session_id": "sess-%03d" % idx,
            "codec": rng.choice(KNOWN_CODECS),
            "resolution_tier": tier,
            "bitrate_kbps": TIER_BITRATE_KBPS[tier] + rng.randint(0, 500),
            "encryption_required": rng.random() < 0.5,
            "desired_start": start,
            "desired_end": min(span, start + rng.randint(10, span // 2)),
        })
    events = [{"time": 0, "available_bandwidth_kbps": config["link_normal_kbps"]}]
    t = rng.randint(5, span // 4)
    while t < span - 5:
        if rng.random() < config.get("dip_probability", 0.6):
            events.append({"time": t,
                           "available_bandwidth_kbps": config["link_dip_kbps"]})
            t += rng.randint(5, 20)
            events.append({"time": min(t, span - 1),
                           "available_bandwidth_kbps": config["link_normal_kbps"]})
        else:
            events.append({"time": t, "available_bandwidth_kbps": rng.choice(
                [config["link_normal_kbps"], config["link_dip_kbps"] * 2])})
        t += rng.randint(10, span // 3)
    return {
        "sessions": {"sessions": sessions},
        "nodes": {"nodes": nodes},
        "link_events": {"events": events},
    }


def write_inputs(generated, data_dir):
    os.makedirs(data_dir, exist_ok=True)
    for name, payload in generated.items():
        with open(os.path.join(data_dir, name + ".json"), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)


def build_ground_truth(data_dir, out_path):
    """生成仅供对照的真值匹配状态与真值节点占用。"""
    catalog, errors, _ = load_catalog(data_dir)
    result = run_full(catalog)
    truth = {"load_errors": errors, "windows": []}
    for w in result["windows"]:
        truth["windows"].append({
            "window_id": w["window"]["window_id"],
            "start": w["window"]["start"],
            "end": w["window"]["end"],
            "matches": {m["session_id"]: m["node_id"] for m in w["matches"]},
            "unmatched": {u["session_id"]: u["reason"] for u in w["unmatched"]},
            "node_occupancy": {row["node_id"]: {
                "session_count": row["session_count"],
                "used_bandwidth_kbps": row["used_bandwidth_kbps"],
            } for row in w["ledger"]},
        })
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(truth, fh, ensure_ascii=False, indent=2, sort_keys=True)
    return truth
