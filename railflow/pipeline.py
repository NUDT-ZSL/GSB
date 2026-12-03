"""计算流水线：配置、全量计算与结果结构（贯穿业务要求 1-5）。"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np

from .adjudicate import adjudicate_flow
from .bandwidth import estimate_all
from .congestion import CongestionParams, build_path_series, simulate_flow
from .model import (
    FLOWS,
    STATIONS,
    default_events,
    generate_messages,
    generate_samples,
)
from .pacing import pace_flow


@dataclass(frozen=True)
class Config:
    horizon: int = 300
    seed: int = 42
    est_window: int = 5          # 带宽估计滑动窗口长度（可配置）
    spike_factor: float = 2.0
    spike_baseline: int = 30
    business_limit_s: float = 30.0
    congestion: CongestionParams = field(default_factory=CongestionParams)
    events: tuple = ()           # 为空则使用 default_events()

    def resolved_events(self) -> list:
        return list(self.events) if self.events else default_events()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["events"] = [asdict(e) for e in self.resolved_events()]
        return d


@dataclass
class Results:
    config: Config
    samples: dict                 # lid -> LinkSample
    estimates: dict               # lid -> {est, flag, win_lo, win_hi}
    traces: dict                  # station -> 逐秒拥塞窗口序列
    messages: list                # 全部 Message
    records: dict                 # station -> {mid: 发送记录}
    sent: dict                    # station -> 每秒发送字节
    adjudication: list            # 全部消息的时限裁决条目

    def late_entries(self) -> list:
        return [e for e in self.adjudication if not e["on_time"]]


def compute_all(cfg: Config) -> Results:
    """全量计算：采样 -> 带宽估计 -> 拥塞窗口 -> 发送调度 -> 时限裁决。"""
    events = cfg.resolved_events()
    samples = generate_samples(events, cfg.horizon, cfg.seed)
    estimates = estimate_all(samples, cfg.est_window, cfg.spike_factor, cfg.spike_baseline)
    messages = generate_messages(events, cfg.horizon)
    by_station = {s: [] for s in STATIONS}
    for m in messages:
        by_station[m.station].append(m)

    traces, records, sent, adjudication = {}, {}, {}, []
    for station in STATIONS:
        path = FLOWS[station]
        path_bw, path_rtt, path_loss = build_path_series(estimates, samples, path, cfg.horizon)
        trace = simulate_flow(path_bw, path_rtt, path_loss, cfg.congestion)
        rec, s = pace_flow(by_station[station], trace["rate"], trace["binding"])
        trace["path_bw"] = path_bw
        trace["path_rtt"] = path_rtt
        trace["path_loss"] = path_loss
        traces[station] = trace
        records[station] = rec
        sent[station] = s
        adjudication.extend(
            adjudicate_flow(
                station, by_station[station], rec, trace, estimates,
                cfg.business_limit_s, cfg.horizon,
            )
        )

    return Results(cfg, samples, estimates, traces, messages, records, sent, adjudication)


def results_equal(a: Results, b: Results, tol: float = 1e-9) -> list:
    """逐秒比对两份结果，返回差异描述列表（空列表表示一致）。"""
    diffs = []
    for lid in a.estimates:
        ea, eb = a.estimates[lid], b.estimates[lid]
        x, y = ea["est"], eb["est"]
        both_nan = np.isnan(x) & np.isnan(y)
        mismatch = (~both_nan) & (np.isnan(x) | np.isnan(y) | (np.abs(x - y) > tol))
        for t in np.nonzero(mismatch)[0]:
            diffs.append(f"链路 {lid} 带宽估计 t={int(t)}: {x[t]} vs {y[t]}")
        fa, fb = ea["flag"], eb["flag"]
        for t in np.nonzero(fa != fb)[0]:
            diffs.append(f"链路 {lid} 估计标记 t={int(t)}: {fa[t]} vs {fb[t]}")
    for st in a.traces:
        ta, tb = a.traces[st], b.traces[st]
        for key in ("cwnd", "ssthresh", "inflight", "rate"):
            mismatch = np.abs(ta[key] - tb[key]) > tol
            for t in np.nonzero(mismatch)[0]:
                diffs.append(f"站场 {st} {key} t={int(t)}: {ta[key][t]} vs {tb[key][t]}")
        for key in ("phase", "binding"):
            for t in np.nonzero(ta[key] != tb[key])[0]:
                diffs.append(f"站场 {st} {key} t={int(t)}: {ta[key][t]} vs {tb[key][t]}")
    for st in a.records:
        ra, rb = a.records[st], b.records[st]
        if set(ra) != set(rb):
            diffs.append(f"站场 {st} 消息集合不一致")
            continue
        for mid in ra:
            ca, cb = ra[mid]["completion"], rb[mid]["completion"]
            if math.isinf(ca) and math.isinf(cb):
                continue
            if abs(ca - cb) > tol:
                diffs.append(f"消息 {mid} 完成时刻: {ca} vs {cb}")
    ea = [(e["mid"], e["on_time"], e["cause"], e["bottleneck_link"]) for e in a.adjudication]
    eb = [(e["mid"], e["on_time"], e["cause"], e["bottleneck_link"]) for e in b.adjudication]
    if ea != eb:
        diffs.append("时限裁决结果不一致")
    return diffs
