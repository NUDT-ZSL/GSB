"""按固定种子确定性生成巡天归档样本数据。

生成内容（写入输出目录）：
  shards_v1.jsonl / shards_v2.jsonl / shards_v3.csv  三版本归档分片声明
  jobs.jsonl      合并作业清单（提交逻辑时刻与时长）
  nodes.json      集群节点台账
  volumes.json    存储卷台账
  events.jsonl    逻辑时刻事件流（节点上下线、存储卷绑定/解绑）
  change.json     策略参数/事件流变化样例（用于增量重算比对）
  manifest.json   生成元信息
"""
from __future__ import annotations

import csv
import json
import os
import random

SEASONS = ("2025A", "2025B", "2026A")
VOLUME_NAMES = ("vol-alpha", "vol-beta", "vol-gamma", "vol-delta")
PRIORITY_NAMES = {5: "critical", 4: "high", 3: "medium", 2: "low", 1: "minimal"}

DEFAULT_SEED = 20261130
SHARD_COUNT = 24
NODE_COUNT = 5


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def _write_jsonl(path, records):
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True))
            fh.write("\n")


def generate(out_dir: str, seed: int = DEFAULT_SEED) -> dict:
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)

    volumes = [
        {
            "volume": name,
            "gateway": f"gw-{1 + idx % 2}",
            "max_attachments": 6 + 2 * idx,
        }
        for idx, name in enumerate(VOLUME_NAMES)
    ]

    nodes = []
    for i in range(1, NODE_COUNT + 1):
        skipped = VOLUME_NAMES[i % len(VOLUME_NAMES)]
        nodes.append(
            {
                "node": f"node-{i:02d}",
                "cores": rng.choice([8, 16, 16, 32]),
                "memory_gib": rng.choice([32, 64, 64, 128]),
                "labels": {"zone": f"zone-{1 + i % 2}", "rack": f"rack-{1 + (i // 2)}"},
                "volumes": [v for v in VOLUME_NAMES if v != skipped],
            }
        )

    shards = []
    for i in range(SHARD_COUNT):
        ra_min = round(rng.uniform(0, 330), 1)
        dec_min = round(rng.uniform(-75, 75), 1)
        shards.append(
            {
                "shard_id": f"SH-{i:03d}",
                "season": SEASONS[i % len(SEASONS)],
                "ra_min": ra_min,
                "ra_max": round(ra_min + rng.uniform(5, 25), 1),
                "dec_min": dec_min,
                "dec_max": round(dec_min + rng.uniform(3, 12), 1),
                "size_gb": round(rng.uniform(50, 800), 1),
                "cpu_cores": rng.choice([1, 2, 2, 4, 4, 8]),
                "mem_gib": rng.choice([4, 8, 8, 16, 32]),
                "priority": rng.randint(1, 5),
                "volumes": rng.sample(list(VOLUME_NAMES), rng.choice([1, 1, 2])),
                "version": ("v1", "v2", "v3")[i % 3],
            }
        )

    v1_records = []
    v2_records = []
    v3_rows = []
    for idx, shard in enumerate(shards):
        if shard["version"] == "v1":
            v1_records.append(
                {
                    "shard_id": shard["shard_id"],
                    "season": shard["season"],
                    "ra_min": shard["ra_min"],
                    "ra_max": shard["ra_max"],
                    "dec_min": shard["dec_min"],
                    "dec_max": shard["dec_max"],
                    "size_gb": shard["size_gb"],
                    "cpu_cores": shard["cpu_cores"],
                    "memory_mb": shard["mem_gib"] * 1024,
                    "priority": shard["priority"],
                    "volumes": list(shard["volumes"]),
                }
            )
        elif shard["version"] == "v2":
            cpu_text = (
                f"{shard['cpu_cores'] * 1000}m"
                if idx % 2 == 0
                else f"{float(shard['cpu_cores'])}"
            )
            v2_records.append(
                {
                    "id": shard["shard_id"],
                    "observing_season": shard["season"],
                    "sky": {
                        "ra": [shard["ra_min"], shard["ra_max"]],
                        "dec": [shard["dec_min"], shard["dec_max"]],
                    },
                    "size_gb": shard["size_gb"],
                    "resources": {
                        "cpu": cpu_text,
                        "memory": f"{shard['mem_gib']}Gi",
                    },
                    "prio": shard["priority"],
                    "mounts": [f"vol://{v}" for v in shard["volumes"]],
                }
            )
        else:
            v3_rows.append(
                {
                    "shard": shard["shard_id"],
                    "season": shard["season"],
                    "ra_lo": shard["ra_min"],
                    "ra_hi": shard["ra_max"],
                    "dec_lo": shard["dec_min"],
                    "dec_hi": shard["dec_max"],
                    "size_gb": shard["size_gb"],
                    "cores_mc": shard["cpu_cores"] * 1000,
                    "mem_gib": shard["mem_gib"],
                    "priority_class": PRIORITY_NAMES[shard["priority"]],
                    "vol_refs": ";".join(shard["volumes"]),
                }
            )

    jobs = []
    for i, shard in enumerate(shards):
        if i % 5 == 4:
            submit_tick = rng.randint(4, 10)
        else:
            submit_tick = rng.choice([0, 0, 1, 1, 2, 2, 3])
        jobs.append(
            {
                "job_id": f"JOB-{i:03d}",
                "shard_id": shard["shard_id"],
                "submit_tick": submit_tick,
                "duration_ticks": rng.randint(2, 6),
            }
        )

    events = [
        {"tick": 4, "type": "node_down", "target": "node-02"},
        {"tick": 6, "type": "volume_unbind", "target": VOLUME_NAMES[1]},
        {"tick": 9, "type": "node_up", "target": "node-02"},
        {"tick": 11, "type": "volume_bind", "target": VOLUME_NAMES[1]},
    ]

    override_job = next(
        (
            j
            for j in jobs
            if j["submit_tick"] >= 2 and shards[jobs.index(j)]["priority"] <= 2
        ),
        jobs[0],
    )
    change = {
        "description": "观测季高峰变更：node-03 临时下线维护，并提升一个排队作业优先级",
        "extra_events": [
            {"tick": 5, "type": "node_down", "target": "node-03"},
            {"tick": 12, "type": "node_up", "target": "node-03"},
        ],
        "priority_overrides": {override_job["job_id"]: 5},
    }

    _write_jsonl(os.path.join(out_dir, "shards_v1.jsonl"), v1_records)
    _write_jsonl(os.path.join(out_dir, "shards_v2.jsonl"), v2_records)
    csv_path = os.path.join(out_dir, "shards_v3.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "shard", "season", "ra_lo", "ra_hi", "dec_lo", "dec_hi",
                "size_gb", "cores_mc", "mem_gib", "priority_class", "vol_refs",
            ],
        )
        writer.writeheader()
        writer.writerows(v3_rows)
    _write_jsonl(os.path.join(out_dir, "jobs.jsonl"), jobs)
    _write_json(os.path.join(out_dir, "nodes.json"), {"nodes": nodes})
    _write_json(os.path.join(out_dir, "volumes.json"), {"volumes": volumes})
    _write_jsonl(os.path.join(out_dir, "events.jsonl"), events)
    _write_json(os.path.join(out_dir, "change.json"), change)
    manifest = {
        "seed": seed,
        "shard_count": SHARD_COUNT,
        "node_count": NODE_COUNT,
        "volume_count": len(volumes),
        "seasons": list(SEASONS),
        "schema_versions": ["v1", "v2", "v3"],
        "files": [
            "shards_v1.jsonl", "shards_v2.jsonl", "shards_v3.csv",
            "jobs.jsonl", "nodes.json", "volumes.json",
            "events.jsonl", "change.json",
        ],
    }
    _write_json(os.path.join(out_dir, "manifest.json"), manifest)
    return manifest
