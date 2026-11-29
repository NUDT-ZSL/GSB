"""汇总裁决清单、拒绝原因、重安置结果与一致性结论，写出结构化 JSON 报告。"""
from __future__ import annotations

import json
import os


def _job_section(jobs, state, tick_logs):
    admission_tick = {}
    admission_node = {}
    admission_position = {}
    for tick in sorted(tick_logs):
        positions = {e["job_id"]: e["position"] for e in tick_logs[tick]["queue"]}
        for entry in tick_logs[tick]["admitted"]:
            admission_tick[entry["job_id"]] = tick
            admission_node[entry["job_id"]] = entry["node"]
            admission_position[entry["job_id"]] = positions.get(entry["job_id"])
    rejections = {}
    for record in state.rejection_log:
        rejections.setdefault(record["job_id"], []).append(
            {"tick": record["tick"], "category": record["category"]}
        )
    section = []
    for job in jobs:
        prov = {
            field: {
                "source_version": src.version,
                "source_path": src.path,
                "source_line": src.line,
            }
            for field, src in sorted(job.provenance.items())
        }
        section.append(
            {
                "job_id": job.job_id,
                "shard_id": job.shard_id,
                "season": job.season,
                "sky": {
                    "ra": [job.ra_min, job.ra_max],
                    "dec": [job.dec_min, job.dec_max],
                },
                "size_gb": job.size_gb,
                "cpu_mc": job.cpu_mc,
                "mem_mib": job.mem_mib,
                "priority": job.priority,
                "volumes": list(job.volumes),
                "submit_tick": job.submit_tick,
                "duration_ticks": job.duration,
                "queue_key": list(job.queue_key),
                "status": state.status[job.job_id],
                "admission_tick": admission_tick.get(job.job_id),
                "node": admission_node.get(job.job_id),
                "queue_position_at_admission": admission_position.get(job.job_id),
                "rejections": rejections.get(job.job_id, []),
                "provenance": prov,
            }
        )
    return section


def build_report(sample, state, tick_logs, recompute_section, progress_section):
    jobs_section = _job_section(sample.jobs, state, tick_logs)
    return {
        "meta": {
            "tool": "gsb",
            "seed": sample.manifest.get("seed"),
            "jobs": len(sample.jobs),
            "nodes": len(sample.nodes),
            "volumes": len(sample.volumes),
            "ticks": len(tick_logs),
        },
        "jobs": jobs_section,
        "ticks": [tick_logs[t] for t in sorted(tick_logs)],
        "reallocations": state.reallocations,
        "incremental_vs_full": recompute_section,
        "progress": progress_section,
    }


def write_report(report, path):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
