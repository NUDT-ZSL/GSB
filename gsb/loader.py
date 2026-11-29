"""读取三版本归档分片声明、作业清单、节点/存储卷台账与事件流，归一为统一模型。

每个分片字段都记录来源 schema 版本、源文件路径与源文件行号，便于回溯源文件行。
"""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, replace

from .model import (
    Job,
    Node,
    Source,
    Volume,
    parse_cpu_millicores,
    parse_memory_mib,
    parse_priority,
)

SHARD_FIELDS = (
    "shard_id", "season", "ra_min", "ra_max", "dec_min", "dec_max",
    "size_gb", "cpu_mc", "mem_mib", "priority", "volumes",
)


@dataclass
class Sample:
    jobs: list
    nodes: list
    volumes: list
    events: list
    change: object
    manifest: dict
    shard_records: list

    @property
    def events_by_tick(self):
        return group_events(self.events)


def group_events(events):
    by_tick = {}
    for ev in events:
        by_tick.setdefault(ev["tick"], []).append(ev)
    for tick in by_tick:
        by_tick[tick].sort(key=lambda e: (e["type"], e["target"]))
    return by_tick


def _read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _read_jsonl(path):
    records = []
    with open(path, "r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            text = line.strip()
            if text:
                records.append((line_no, json.loads(text)))
    return records


def _prov(version, path, line):
    return {name: Source(version, path, line) for name in SHARD_FIELDS}


def _load_v1(path):
    """v1：JSONL，角度制天区、核数数值、memory_mb、裸存储卷名。"""
    out = []
    for line_no, rec in _read_jsonl(path):
        norm = {
            "shard_id": rec["shard_id"],
            "season": rec["season"],
            "ra_min": float(rec["ra_min"]),
            "ra_max": float(rec["ra_max"]),
            "dec_min": float(rec["dec_min"]),
            "dec_max": float(rec["dec_max"]),
            "size_gb": float(rec["size_gb"]),
            "cpu_mc": parse_cpu_millicores(rec["cpu_cores"]),
            "mem_mib": parse_memory_mib(rec["memory_mb"]),
            "priority": parse_priority(rec["priority"]),
            "volumes": tuple(rec["volumes"]),
        }
        out.append((norm, _prov("v1", os.path.basename(path), line_no)))
    return out


def _load_v2(path):
    """v2：JSONL，嵌套 sky/resources，CPU/内存为字符串单位，挂载写 vol:// 前缀。"""
    out = []
    for line_no, rec in _read_jsonl(path):
        norm = {
            "shard_id": rec["id"],
            "season": rec["observing_season"],
            "ra_min": float(rec["sky"]["ra"][0]),
            "ra_max": float(rec["sky"]["ra"][1]),
            "dec_min": float(rec["sky"]["dec"][0]),
            "dec_max": float(rec["sky"]["dec"][1]),
            "size_gb": float(rec["size_gb"]),
            "cpu_mc": parse_cpu_millicores(rec["resources"]["cpu"]),
            "mem_mib": parse_memory_mib(rec["resources"]["memory"]),
            "priority": parse_priority(rec["prio"]),
            "volumes": tuple(
                m[len("vol://"):] if m.startswith("vol://") else m
                for m in rec["mounts"]
            ),
        }
        out.append((norm, _prov("v2", os.path.basename(path), line_no)))
    return out


def _load_v3(path):
    """v3：CSV，毫核/GiB 单位、优先级等级字符串、分号分隔存储卷引用。"""
    out = []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row_no, row in enumerate(reader, 2):
            norm = {
                "shard_id": row["shard"],
                "season": row["season"],
                "ra_min": float(row["ra_lo"]),
                "ra_max": float(row["ra_hi"]),
                "dec_min": float(row["dec_lo"]),
                "dec_max": float(row["dec_hi"]),
                "size_gb": float(row["size_gb"]),
                "cpu_mc": parse_cpu_millicores(f"{row['cores_mc']}m"),
                "mem_mib": parse_memory_mib(f"{row['mem_gib']}Gi"),
                "priority": parse_priority(row["priority_class"]),
                "volumes": tuple(v for v in row["vol_refs"].split(";") if v),
            }
            out.append((norm, _prov("v3", os.path.basename(path), row_no)))
    return out


def _load_nodes(path):
    payload = _read_json(path)
    nodes = []
    for rec in payload["nodes"]:
        nodes.append(
            Node(
                name=rec["node"],
                cores_mc=parse_cpu_millicores(rec["cores"]),
                mem_mib=parse_memory_mib(f"{rec['memory_gib']}Gi"),
                labels=dict(rec.get("labels", {})),
                volumes=tuple(rec.get("volumes", [])),
            )
        )
    return nodes


def _load_volumes(path):
    payload = _read_json(path)
    return [
        Volume(
            name=rec["volume"],
            gateway=rec["gateway"],
            max_attachments=int(rec["max_attachments"]),
        )
        for rec in payload["volumes"]
    ]


def load_sample(sample_dir) -> Sample:
    shards = []
    shards += _load_v1(os.path.join(sample_dir, "shards_v1.jsonl"))
    shards += _load_v2(os.path.join(sample_dir, "shards_v2.jsonl"))
    shards += _load_v3(os.path.join(sample_dir, "shards_v3.csv"))
    by_shard = {}
    for norm, prov in shards:
        if norm["shard_id"] in by_shard:
            raise ValueError(f"分片重复登记: {norm['shard_id']}")
        by_shard[norm["shard_id"]] = (norm, prov)

    jobs = []
    job_rows = _read_jsonl(os.path.join(sample_dir, "jobs.jsonl"))
    for index, (_line_no, rec) in enumerate(job_rows):
        norm, prov = by_shard[rec["shard_id"]]
        jobs.append(
            Job(
                job_id=rec["job_id"],
                shard_id=norm["shard_id"],
                season=norm["season"],
                ra_min=norm["ra_min"],
                ra_max=norm["ra_max"],
                dec_min=norm["dec_min"],
                dec_max=norm["dec_max"],
                size_gb=norm["size_gb"],
                cpu_mc=norm["cpu_mc"],
                mem_mib=norm["mem_mib"],
                priority=norm["priority"],
                volumes=norm["volumes"],
                submit_tick=int(rec["submit_tick"]),
                duration=int(rec["duration_ticks"]),
                index=index,
                provenance=dict(prov),
            )
        )

    events = [
        rec for _, rec in _read_jsonl(os.path.join(sample_dir, "events.jsonl"))
    ]
    change_path = os.path.join(sample_dir, "change.json")
    change = _read_json(change_path) if os.path.exists(change_path) else None
    manifest_path = os.path.join(sample_dir, "manifest.json")
    manifest = _read_json(manifest_path) if os.path.exists(manifest_path) else {}
    return Sample(
        jobs=jobs,
        nodes=_load_nodes(os.path.join(sample_dir, "nodes.json")),
        volumes=_load_volumes(os.path.join(sample_dir, "volumes.json")),
        events=events,
        change=change,
        manifest=manifest,
        shard_records=[norm for norm, _ in shards],
    )


def apply_change(jobs, events, change):
    """应用策略参数/事件流变化，返回 (新作业列表, 新事件列表)。"""
    overrides = (change or {}).get("priority_overrides", {})
    new_jobs = [
        replace(j, priority=int(overrides[j.job_id]))
        if j.job_id in overrides
        else j
        for j in jobs
    ]
    new_events = list(events) + list((change or {}).get("extra_events", []))
    return new_jobs, new_events


def affected_start_tick(jobs, change):
    """变化影响的起始逻辑时刻：新增事件时刻与优先级变更作业提交时刻的最小值。"""
    ticks = [int(ev["tick"]) for ev in (change or {}).get("extra_events", [])]
    by_id = {j.job_id: j for j in jobs}
    for job_id in (change or {}).get("priority_overrides", {}):
        ticks.append(by_id[job_id].submit_tick)
    return min(ticks) if ticks else 0


def compute_tick_cap(jobs, events):
    max_submit = max((j.submit_tick for j in jobs), default=0)
    total_duration = sum(j.duration for j in jobs)
    max_event = max((int(ev["tick"]) for ev in events), default=0)
    return max_submit + total_duration + max_event + 50
