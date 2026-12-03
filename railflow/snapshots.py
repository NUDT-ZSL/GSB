"""版本化快照（业务要求 7）。

每次参数调整或事件变化后生成一个版本目录：
    out/snapshots/v001/
        meta.json       版本标识、配置与事件摘要、创建时间
        samples.npz     当时链路采样（被覆盖后仍可回溯）
        estimates.npz   逐秒带宽估计与标记
        traces.npz      逐秒拥塞窗口、慢启动阈值、在途字节等
        messages.json   消息发送记录与时限裁决结果
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .congestion import CongestionParams
from .model import LINKS, LinkSample, Message, TrainEvent
from .pipeline import Config, Results


def _json_default(obj):
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, float) and math.isinf(obj):
        return "inf"
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"不可序列化: {type(obj)!r}")


def _next_version(root: Path) -> str:
    existing = sorted(p.name for p in root.glob("v*") if p.is_dir())
    if not existing:
        return "v001"
    return f"v{int(existing[-1][1:]) + 1:03d}"


def save_snapshot(results: Results, root: str | Path, note: str = "") -> str:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    version = _next_version(root)
    vdir = root / version
    vdir.mkdir()

    np.savez(
        vdir / "samples.npz",
        **{f"{lid}_{k}": getattr(s, k) for lid, s in results.samples.items()
           for k in ("bw", "rtt", "loss")},
    )
    est_arrays = {}
    for lid, v in results.estimates.items():
        for k, arr in v.items():
            est_arrays[f"{lid}_{k}"] = np.asarray(arr)
    np.savez(vdir / "estimates.npz", **est_arrays)
    tr_arrays = {}
    for st, tr in results.traces.items():
        for k, v in tr.items():
            if k != "final_state":
                tr_arrays[f"{st}_{k}"] = np.asarray(v)
    for st, arr in results.sent.items():
        tr_arrays[f"{st}__sent"] = arr
    np.savez(vdir / "traces.npz", **tr_arrays)

    payload = {
        "records": results.records,
        "adjudication": results.adjudication,
        "messages": [asdict(m) for m in results.messages],
    }
    (vdir / "messages.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1, default=_json_default),
        encoding="utf-8",
    )
    meta = {
        "version": version,
        "note": note,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "config": results.config.to_dict(),
        "final_state": {st: tr["final_state"] for st, tr in results.traces.items()},
        "late_count": len(results.late_entries()),
        "message_count": len(results.messages),
    }
    (vdir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1, default=_json_default),
        encoding="utf-8",
    )
    return version


def list_snapshots(root: str | Path) -> list:
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p.name for p in root.glob("v*") if p.is_dir())


def load_snapshot(root: str | Path, version: str) -> Results:
    """按版本回溯：恢复当时的采样、带宽估计、窗口序列与裁决结论。"""
    vdir = Path(root) / version
    meta = json.loads((vdir / "meta.json").read_text(encoding="utf-8"))
    cfg_d = meta["config"]
    cfg = Config(
        horizon=cfg_d["horizon"],
        seed=cfg_d["seed"],
        est_window=cfg_d["est_window"],
        spike_factor=cfg_d["spike_factor"],
        spike_baseline=cfg_d["spike_baseline"],
        business_limit_s=cfg_d["business_limit_s"],
        congestion=CongestionParams.from_dict(cfg_d["congestion"]),
        events=tuple(TrainEvent(**e) for e in cfg_d["events"]),
    )
    samples_np = np.load(vdir / "samples.npz")
    samples = {
        link.lid: LinkSample(
            link.lid,
            samples_np[f"{link.lid}_bw"],
            samples_np[f"{link.lid}_rtt"],
            samples_np[f"{link.lid}_loss"],
        )
        for link in LINKS
    }
    est_np = np.load(vdir / "estimates.npz", allow_pickle=True)
    estimates = {}
    for link in LINKS:
        lid = link.lid
        estimates[lid] = {
            k[len(lid) + 1:]: est_np[k] for k in est_np.files if k.startswith(f"{lid}_")
        }
    tr_np = np.load(vdir / "traces.npz", allow_pickle=True)
    stations = sorted({k.split("_", 1)[0] for k in tr_np.files if "__sent" not in k})
    traces, sent = {}, {}
    for st in stations:
        traces[st] = {
            k[len(st) + 1:]: tr_np[k]
            for k in tr_np.files
            if k.startswith(f"{st}_") and "__sent" not in k
        }
        traces[st]["final_state"] = meta["final_state"][st]
        sent[st] = tr_np[f"{st}__sent"]
    payload = json.loads((vdir / "messages.json").read_text(encoding="utf-8"))
    messages = [Message(**m) for m in payload["messages"]]
    records = {st: payload["records"][st] for st in payload["records"]}
    for st in records:
        for rec in records[st].values():
            if rec["completion"] == "inf":
                rec["completion"] = math.inf
            rec["segments"] = {int(k): v for k, v in rec.get("segments", {}).items()}
    for e in payload["adjudication"]:
        if e["completion"] == "inf":
            e["completion"] = math.inf
    return Results(
        cfg, samples, estimates, traces, messages, records, sent, payload["adjudication"]
    )
