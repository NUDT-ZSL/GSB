"""固定种子的潜航分片、节点与故障事件样本生成器（业务要求 8）。

样本内置真值：分片可用性、负载基线、拓扑序列、容量缺口与裁决分支的
期望值均由本模块以独立实现推算，供验收时与流水线输出比对。
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

GB = 1024 ** 3
MB = 1024 ** 2
DATA_TYPES = ("image", "sonar", "sensor")

DEFAULT_CONFIG = {
    "safety_watermark_percent": 85,
    "gap_threshold_bytes": 256 * MB,
    "default_write_bandwidth_bps": 128 * MB,
    "min_throttle_bps": 32 * MB,
    "degrade_load_relief": 15,
    "criticality": {"image": 3, "sonar": 2, "sensor": 1},
    "non_critical_types": ["sensor"],
    "recovery_start": "2026-12-08T02:00:00Z",
}


def dump_json(obj, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _checksum(shard_id, seed):
    return hashlib.sha1(f"{shard_id}:{seed}".encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 真值独立推算（与 recovery 流水线实现分离）
# ---------------------------------------------------------------------------

def truth_events(shards, nodes, events):
    """逐事件推导降级/不可用分片与负载基线（独立实现）。"""
    online = {n["node_id"]: bool(n["online"]) for n in nodes}
    load = {n["node_id"]: int(n["read_load"]) for n in nodes}
    base_load = dict(load)
    results = []
    for event in events:
        nid = event["node_id"]
        if event["action"] == "offline":
            online[nid] = False
            holders = sorted({
                rep
                for s in shards if nid in s["replicas"]
                for rep in s["replicas"]
                if rep != nid and online.get(rep, False)
            })
            if holders:
                share, rem = divmod(load[nid], len(holders))
                for k, holder in enumerate(holders):
                    load[holder] += share + (1 if k < rem else 0)
        elif event["action"] == "online":
            online[nid] = True
            load[nid] = base_load[nid]
        degraded, unavailable = [], []
        for s in shards:
            n_on = sum(1 for rep in s["replicas"] if online.get(rep, False))
            if n_on == 0:
                unavailable.append(s["shard_id"])
            elif n_on < len(s["replicas"]):
                degraded.append(s["shard_id"])
        results.append({
            "seq": event["seq"],
            "affected_nodes": [nid],
            "degraded_shards": sorted(degraded),
            "unavailable_shards": sorted(unavailable),
            "offline_nodes": sorted(n for n, ok in online.items() if not ok),
            "load_baseline": dict(sorted(load.items())),
        })
    return results, online


def truth_classification(shards, online):
    unrecoverable, single = [], []
    for s in shards:
        n_on = sum(1 for rep in s["replicas"] if online.get(rep, False))
        if n_on == 0:
            unrecoverable.append(s["shard_id"])
        elif n_on == 1:
            single.append(s["shard_id"])
    return {
        "unrecoverable": sorted(unrecoverable),
        "recoverable_single": sorted(single),
        "counts": {
            "unrecoverable": len(unrecoverable),
            "recoverable_single": len(single),
        },
    }


def truth_topo(steps):
    deps = {s["step_id"]: sorted(set(s.get("depends_on", []))) for s in steps}
    order, done = [], set()
    remaining = dict(deps)
    while remaining:
        ready = sorted(sid for sid, d in remaining.items() if all(x in done for x in d))
        if not ready:
            break
        sid = ready[0]
        order.append(sid)
        done.add(sid)
        del remaining[sid]
    return order


def truth_capacity(steps, order, nodes, watermark_percent):
    used = {n["node_id"]: int(n["used_bytes"]) for n in nodes}
    watermark = {n["node_id"]: int(n["capacity_bytes"]) * watermark_percent // 100
                 for n in nodes}
    by_id = {s["step_id"]: s for s in steps}
    rows = []
    for sid in order:
        step = by_id[sid]
        node = step["target_node"]
        used[node] += int(step["write_bytes"])
        rows.append({
            "step_id": sid,
            "target_node": node,
            "write_bytes": int(step["write_bytes"]),
            "used_after": used[node],
            "watermark": watermark[node],
            "gap_bytes": max(0, used[node] - watermark[node]),
        })
    return rows


# ---------------------------------------------------------------------------
# 样本生成
# ---------------------------------------------------------------------------

def _build_manual(degraded, nodes, online, rng, config):
    """为降级分片生成恢复步骤（手册顺序：大分片优先）。"""
    steps = []
    for shard in sorted(degraded, key=lambda s: -s["size_bytes"]):
        targets = [n for n in nodes
                   if online[n["node_id"]] and n["node_id"] not in shard["replicas"]]
        if not targets:
            continue
        target = sorted(
            targets,
            key=lambda n: (-(n["capacity_bytes"] - n["used_bytes"]), n["node_id"]),
        )[0]
        deps = []
        if steps and rng.random() < 0.3:
            deps = [rng.choice([s["step_id"] for s in steps])]
        steps.append({
            "step_id": f"R{len(steps) + 1:02d}",
            "shard_id": shard["shard_id"],
            "target_node": target["node_id"],
            "write_bytes": shard["size_bytes"],
            "depends_on": deps,
            "max_duration_sec": 3 * (-(-shard["size_bytes"] // config["min_throttle_bps"])),
        })
    return steps


def _write_sample(out, nodes, shards, events, steps, config, truth, version=1):
    dump_json({"version": version, "nodes": nodes}, out / "nodes.json")
    dump_json({"shards": shards}, out / "shards.json")
    dump_json({"events": events}, out / "events.json")
    dump_json({"steps": steps}, out / "manual.json")
    dump_json(config, out / "thresholds.json")
    dump_json(truth, out / "truth.json")


def _generate_boundary(out, config):
    """容量边界样本：精确构造缺口跨越阈值的步骤序列。"""
    watermark = 10 * GB * 85 // 100
    nodes = [
        {"node_id": "N1", "capacity_bytes": 10 * GB,
         "used_bytes": watermark - 100 * MB, "read_load": 60, "online": True},
        {"node_id": "N2", "capacity_bytes": 8 * GB,
         "used_bytes": 4 * GB, "read_load": 40, "online": True},
        {"node_id": "N3", "capacity_bytes": 10 * GB,
         "used_bytes": 4 * GB, "read_load": 30, "online": True},
    ]

    def shard(sid, stype, size_mb, replicas):
        return {
            "shard_id": sid,
            "data_type": stype,
            "size_bytes": size_mb * MB,
            "replicas": sorted(replicas),
            "checksum": _checksum(sid, "boundary"),
        }

    shards = [
        shard("SA", "image", 400, ["N2", "N3"]),
        shard("SB", "sensor", 150, ["N1", "N2"]),
        shard("SC", "sensor", 300, ["N2", "N3"]),
        shard("SD", "image", 50, ["N2"]),
        shard("SE", "sensor", 700, ["N2", "N3"]),
        shard("SF", "image", 500, ["N1", "N2"]),
    ]
    events = [
        {"seq": 1, "time": "2026-12-08T01:30:00Z", "node_id": "N2", "action": "offline"},
    ]

    def step(idx, sid, size_mb):
        return {
            "step_id": f"R{idx:02d}",
            "shard_id": sid,
            "target_node": "N1",
            "write_bytes": size_mb * MB,
            "depends_on": [],
            "max_duration_sec": 3 * (-(-size_mb * MB // config["min_throttle_bps"])),
        }

    steps = [
        step(1, "SB", 150),
        step(2, "SA", 400),
        step(3, "SC", 300),
        step(4, "SE", 700),
        step(5, "SF", 500),
    ]
    truth_ev, online = truth_events(shards, nodes, events)
    order = truth_topo(steps)
    cap_rows = truth_capacity(steps, order, nodes, config["safety_watermark_percent"])
    truth = {
        "events": truth_ev,
        "final": truth_classification(shards, online),
        "topo_order": order,
        "capacity_rows": cap_rows,
        "adjudicated_steps": [
            r["step_id"] for r in cap_rows if r["gap_bytes"] > config["gap_threshold_bytes"]
        ],
    }
    _write_sample(Path(out), nodes, shards, events, steps, config, truth)


def generate(seed, out_dir, scenario="normal"):
    """生成一组固定种子样本到 out_dir。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    config = dict(DEFAULT_CONFIG)
    if scenario == "boundary":
        _generate_boundary(out, config)
        return

    rng = random.Random(seed)
    node_count = 4 + seed % 3
    nodes = []
    for i in range(node_count):
        capacity = rng.choice([8, 12, 16, 20]) * GB
        nodes.append({
            "node_id": f"N{i + 1}",
            "capacity_bytes": capacity,
            "used_bytes": capacity * rng.randint(55, 80) // 100,
            "read_load": rng.randint(20, 90),
            "online": True,
        })
    node_ids = [n["node_id"] for n in nodes]

    shard_count = 12 + seed % 5
    shards = []
    for i in range(shard_count):
        sid = f"S{i + 1:02d}"
        shards.append({
            "shard_id": sid,
            "data_type": rng.choices(DATA_TYPES, weights=[4, 3, 3])[0],
            "size_bytes": rng.randint(200, 3000) * MB,
            "replicas": sorted(rng.sample(node_ids, rng.choices([1, 2, 3], weights=[3, 5, 2])[0])),
            "checksum": _checksum(sid, seed),
        })
    # 保证样本覆盖关键分支：一个不可恢复分片、一个单副本可恢复分片
    shards[0]["replicas"] = ["N2"]
    shards[1]["replicas"] = ["N1", "N2"]
    if scenario == "cycle":
        for i in range(2, 6):
            shards[i]["replicas"] = ["N1", "N2"]

    offline_nodes = ["N2"] + (["N3"] if seed % 2 == 0 else [])
    events = [
        {
            "seq": j + 1,
            "time": f"2026-12-08T01:{30 + j * 10:02d}:00Z",
            "node_id": nid,
            "action": "offline",
        }
        for j, nid in enumerate(offline_nodes)
    ]

    truth_ev, online = truth_events(shards, nodes, events)
    degraded_ids = set(truth_ev[-1]["degraded_shards"])
    degraded = [s for s in shards if s["shard_id"] in degraded_ids]
    steps = _build_manual(degraded, nodes, online, rng, config)

    topo = truth_topo(steps)
    cap_rows = truth_capacity(steps, topo, nodes, config["safety_watermark_percent"])
    truth = {
        "events": truth_ev,
        "final": truth_classification(shards, online),
        "topo_order": topo,
        "capacity_rows": cap_rows,
        "adjudicated_steps": [
            r["step_id"] for r in cap_rows if r["gap_bytes"] > config["gap_threshold_bytes"]
        ],
    }

    if scenario == "cycle":
        steps[0]["depends_on"] = ["R03"]
        steps[1]["depends_on"] = ["R01"]
        steps[2]["depends_on"] = ["R02"]
        truth["expected_cycle_members"] = ["R01", "R02", "R03"]
        truth["topo_order"] = []
        truth["capacity_rows"] = []
        truth["adjudicated_steps"] = []

    if scenario == "corrupt":
        shards[2]["replicas"] = shards[2]["replicas"] + ["N99"]
        shards[3].pop("checksum")
        shards[4]["size_bytes"] = -100
        shards[5]["replicas"] = [shards[5]["replicas"][0], shards[5]["replicas"][0]]
        nodes[1]["read_load"] = -5
        nodes[2]["used_bytes"] = nodes[2]["capacity_bytes"] + 1
        truth["expected_issue_keywords"] = [
            "N99", "校验摘要", "size_bytes", "read_load", "used_bytes", "重复",
        ]

    _write_sample(out, nodes, shards, events, steps, config, truth)
