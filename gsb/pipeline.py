"""端到端管线：生成 -> 装载校验 -> 健康判定 -> 路径传播 -> 归因 -> 快照 -> 核对。"""
from __future__ import annotations

import json
import os
from typing import Any

from gsb import attribution as attr_mod
from gsb import generator, health, loader, pathprop, reference, snapshot, verify


def load_config(config_path: str) -> dict[str, Any]:
    with open(config_path, encoding="utf-8") as fh:
        return json.load(fh)


def run(config_path: str = "configs/scenario.json",
        out_root: str = "outputs") -> dict[str, Any]:
    cfg = load_config(config_path)
    raw_dir = os.path.join(out_root, "raw")
    results_dir = os.path.join(out_root, "results")
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(results_dir, exist_ok=True)

    manifest = generator.generate(cfg, raw_dir)
    loaded = loader.load_and_validate(cfg, raw_dir)
    cfg_with_events = dict(cfg)
    cfg_with_events["_valid_events"] = loaded["events"]

    health_result = health.evaluate(cfg, loaded)
    propagation = pathprop.decide_end_to_end(cfg, health_result)
    attribution = attr_mod.attribute(cfg_with_events, health_result, propagation)
    reference_result = reference.recompute(cfg, loaded)
    verification = verify.verify(cfg, loaded, health_result, propagation,
                                 attribution, reference_result, manifest)

    # 逐探针逐跳健康态序列（含每次切换依据指标）
    series_out = {
        pid: {str(hop): [
            {"window": p["window"], "logical_time_ms": p["logical_time_ms"],
             "state": p["state"], "alive": p["alive"],
             "window_severity": p["window_severity"], "metrics": p["metrics"]}
            for p in points]
            for hop, points in hops.items()}
        for pid, hops in health_result["health_series"].items()
    }
    snapshot.write_json(os.path.join(results_dir, "load_report.json"), {
        "stats": loaded["stats"],
        "load_errors": loaded["load_errors"],
        "probe_hop_lists": loaded["probe_hop_lists"],
    })
    snapshot.write_json(os.path.join(results_dir, "health_series.json"), {
        "config_version": cfg["config_version"], "scenario_id": cfg["scenario_id"],
        "health_series": series_out,
        "transitions": health_result["transitions"],
    })
    snapshot.write_json(os.path.join(results_dir, "end_to_end_table.json"), {
        "end_to_end_table": propagation["end_to_end_table"],
        "contradictions": propagation["contradictions"],
    })
    snapshot.write_json(os.path.join(results_dir, "fault_attribution.json"), attribution)
    snapshot.write_json(os.path.join(results_dir, "verification_report.json"), verification)

    snapshot.write_snapshot(cfg, results_dir, {
        "health_series": series_out,
        "transitions": health_result["transitions"],
        "outage_candidates": attribution["outage_candidates"],
        "degradation_candidates": attribution["degradation_candidates"],
        "probe_anomalies": attribution["probe_anomalies"],
        "affected_devices": attribution["affected_devices"],
        "subnet_hop_summaries": attribution["subnet_hop_summaries"],
        "remediation_order": attribution["remediation_order"],
    })
    return {
        "manifest": manifest, "loaded": loaded, "health": health_result,
        "propagation": propagation, "attribution": attribution,
        "reference": reference_result, "verification": verification,
        "results_dir": results_dir,
    }


def review(config_path: str, out_root: str = "outputs") -> dict[str, Any]:
    """回滚后复盘：加载历史快照（带版本守卫），对齐升级停滞与链路中断时段。"""
    cfg = load_config(config_path)
    snap = snapshot.load_snapshot(cfg, os.path.join(out_root, "results"))
    payload = snap["payload"]
    alignments: list[dict[str, Any]] = []
    for dev in payload["affected_devices"]:
        outage = dev.get("linked_outage_candidate")
        alignments.append({
            "device_id": dev["device_id"], "subnet": dev["subnet"],
            "stall_onset_window": dev["stall_onset_window"],
            "disposition": dev["disposition"],
            "outage_window": None if outage is None else [outage["start_window"],
                                                          outage["end_window"]],
            "aligned": outage is not None
                       and dev["stall_onset_window"] <= outage["end_window"] + 1,
        })
    return {"snapshot_config_version": snap["config_version"],
            "scenario_id": snap["scenario_id"], "alignments": alignments}
