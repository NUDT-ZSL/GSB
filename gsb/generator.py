"""固定种子的确定性采样/事件生成器。

同一配置下重复运行产出字节级一致的 probe_samples.jsonl 与 upgrade_events.jsonl，
并在固定行位注入越界/缺失引用记录，供装载校验环节核对。
"""
from __future__ import annotations

import json
import os
from typing import Any

import numpy as np


def _rng(seed: int, *parts: int) -> np.random.RandomState:
    state = np.random.RandomState((seed + sum((i + 1) * p for i, p in enumerate(parts))) & 0x7FFFFFFF)
    return state


def _in_window(window: int, span: dict[str, int]) -> bool:
    return span["start_window"] <= window <= span["end_window"]


def _attempt(rng: np.random.RandomState, loss_p: float, mean: float, sd: float,
             floor: float) -> dict[str, Any]:
    if rng.random_sample() < loss_p:
        return {"ok": False, "rtt_ms": None}
    rtt = max(floor, float(rng.normal(mean, sd)))
    return {"ok": True, "rtt_ms": round(rtt, 3)}


def _base_latency(hop: int) -> float:
    return 10.0 + hop * 7.0


def generate(cfg: dict[str, Any], raw_dir: str) -> dict[str, Any]:
    os.makedirs(raw_dir, exist_ok=True)
    seed = int(cfg["seed"])
    n_windows = int(cfg["window"]["n_windows"])
    tick = int(cfg["window"]["tick_seconds"])
    attempts_per_window = int(cfg["window"]["probe_attempts"])
    gt = cfg["ground_truth"]

    outages = {(o["subnet"], o["hop"]): o for o in gt["outages"]}
    degradations = {(d["subnet"], d["hop"]): d for d in gt["degradations"]}
    probe_loss = {p["probe_id"]: p for p in gt["probe_loss"]}
    target_hops = {h["hop"] for h in cfg["hops"]}

    sample_path = os.path.join(raw_dir, "probe_samples.jsonl")
    event_path = os.path.join(raw_dir, "upgrade_events.jsonl")
    injected: list[dict[str, Any]] = []
    sample_records: list[dict[str, Any]] = []
    event_records: list[dict[str, Any]] = []

    sample_no = 0
    for probe in cfg["probes"]:
        pid = probe["probe_id"]
        subnet = probe["subnet"]
        lost = probe_loss.get(pid)
        for window in range(n_windows):
            logical_ms = window * tick * 1000
            alive = not (lost is not None and _in_window(window, lost))
            sample_records.append({
                "record_type": "heartbeat", "record_no": sample_no,
                "probe_id": pid, "window": window,
                "logical_time_ms": logical_ms, "alive": bool(alive),
            })
            sample_no += 1
            if not alive:
                continue
            for hop in probe["path"]:
                rng = _rng(seed, window, int(pid.split("-")[-1][1:]) * 31, hop * 7)
                outage_self = outages.get((subnet, hop))
                upstream_outage = next(
                    (o for hh in probe["path"]
                     for o in [outages.get((subnet, hh))]
                     if o is not None and hh < hop and _in_window(window, o)), None)
                degraded = degradations.get((subnet, hop))
                base = _base_latency(hop)
                attempts: list[dict[str, Any]] = []
                if outage_self is not None and _in_window(window, outage_self):
                    for _ in range(attempts_per_window):
                        attempts.append(_attempt(rng, 0.97, 300.0, 20.0, base))
                elif upstream_outage is not None:
                    # 矛盾采样：上游中断，下游仍偶有应答
                    for _ in range(attempts_per_window):
                        attempts.append(_attempt(rng, 0.90, 285.0, 18.0, base))
                elif degraded is not None and _in_window(window, degraded):
                    for _ in range(attempts_per_window):
                        attempts.append(_attempt(rng, 0.30, base + 105.0, 22.0, base))
                else:
                    for _ in range(attempts_per_window):
                        attempts.append(_attempt(rng, 0.02, base, 2.5, 0.5))
                sample_records.append({
                    "record_type": "probe_sample", "record_no": sample_no,
                    "probe_id": pid, "window": window,
                    "logical_time_ms": logical_ms, "hop": hop,
                    "attempts": attempts,
                })
                sample_no += 1

    # --- 固定位置注入脏记录（确定性，不参与健康判定） ---
    bad_samples = [
        {"record_type": "probe_sample", "probe_id": "probe-A1", "window": 2,
         "logical_time_ms": 2 * tick * 1000,
         "attempts": [{"ok": True, "rtt_ms": 12.0}],
         "_bad": "missing_probe_id_field"},
        {"record_type": "probe_sample", "probe_id": "probe-X9", "window": 3,
         "logical_time_ms": 3 * tick * 1000, "hop": 2,
         "attempts": [{"ok": False, "rtt_ms": None}],
         "_bad": "unknown_probe_id"},
        {"record_type": "probe_sample", "probe_id": "probe-B1", "window": 6,
         "logical_time_ms": 6 * tick * 1000, "hop": 9,
         "attempts": [{"ok": False, "rtt_ms": None}],
         "_bad": "hop_out_of_range"},
    ]
    bad_events = [
        {"record_type": "upgrade_event", "device_id": "dev-Z999", "ip": "10.99.0.9",
         "subnet": "10.99.0.0/16", "window": 4, "logical_time_ms": 4 * tick * 1000,
         "state": "REPORT", "_bad": "unknown_subnet"},
        {"record_type": "upgrade_event", "device_id": "dev-Z998", "ip": "10.99.0.8",
         "window": 4, "logical_time_ms": 4 * tick * 1000,
         "state": "REPORT", "_bad": "missing_subnet_field"},
    ]

    # 在第 30 个有效采样记录后插入全部脏采样，保证行位固定
    insert_at = min(30, len(sample_records))
    for rec in bad_samples:
        rec = dict(rec)
        rec["record_no"] = sample_no
        sample_no += 1
        sample_records.insert(insert_at, rec)
        insert_at += 1

    event_no = 0
    for dev in gt["device_silence"]:
        last_window = dev["last_window"]
        if last_window == -1:
            planned = [(0, "ENROLLED"), (2, "DOWNLOADING"), (4, "INSTALLING"),
                       (6, "REPORT"), (8, "COMPLETED")]
        else:
            # 在静默点前动态安排状态推进，最后一条事件落在静默点上，
            # 使停滞判定完全由事件流自身推导（不依赖真值字段）。
            state_ladder = ["ENROLLED", "DOWNLOADING", "INSTALLING", "REPORT"]
            span = max(last_window, 1)
            planned = []
            for idx, state in enumerate(state_ladder):
                window = min(last_window, round(span * idx / (len(state_ladder) - 1)))
                if not planned or window > planned[-1][0]:
                    planned.append((window, state))
                else:
                    planned.append((planned[-1][0] + 1, state))
        for window, state in planned:
            event_records.append({
                "record_type": "upgrade_event", "record_no": event_no,
                "device_id": dev["device_id"], "ip": dev["ip"], "subnet": dev["subnet"],
                "window": window, "logical_time_ms": window * tick * 1000,
                "state": state,
            })
            event_no += 1
    for rec in bad_events:
        rec = dict(rec)
        rec["record_no"] = event_no
        event_no += 1
        event_records.append(rec)

    sample_lines: list[str] = []
    for line_idx, rec in enumerate(sample_records, start=1):
        if "_bad" in rec:
            kind = rec.pop("_bad")
            injected.append({"file": os.path.basename(sample_path), "line_no": line_idx,
                             "record_no": rec.get("record_no"), "kind": kind})
            if kind == "missing_probe_id_field":
                rec.pop("probe_id", None)
        sample_lines.append(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    event_lines: list[str] = []
    for line_idx, rec in enumerate(event_records, start=1):
        if "_bad" in rec:
            kind = rec.pop("_bad")
            injected.append({"file": os.path.basename(event_path), "line_no": line_idx,
                             "record_no": rec.get("record_no"), "kind": kind})
            if kind == "missing_subnet_field":
                rec.pop("subnet", None)
        event_lines.append(json.dumps(rec, ensure_ascii=False, sort_keys=True))

    with open(sample_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(sample_lines) + "\n")
    with open(event_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(event_lines) + "\n")

    manifest = {
        "scenario_id": cfg["scenario_id"],
        "seed": seed,
        "config_version": cfg["config_version"],
        "n_windows": n_windows,
        "tick_seconds": tick,
        "target_hops": sorted(target_hops),
        "injected_errors": injected,
        "files": {
            "probe_samples": os.path.basename(sample_path),
            "upgrade_events": os.path.basename(event_path),
        },
    }
    with open(os.path.join(raw_dir, "gen_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2, sort_keys=True)
    return manifest
