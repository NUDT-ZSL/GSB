"""增量重算（业务要求 6）：参数调整或事件变化时只重算受影响的链路与消息。

影响传播规则：
  * 事件变化 -> 重新生成采样，逐链路比对，采样变化的链路从首个差异秒重算估计；
  * 估计参数（窗口长度等）变化 -> 全部链路的估计从 t=0 重算；
  * 拥塞参数变化 -> 全部流的窗口序列从 t=0 重算，估计结果沿用；
  * 流的路径上任一跳估计/时延/丢包变化 -> 该流从首个变化秒携带状态续算；
  * 消息集合变化 -> 该流从首个增删消息的业务时刻重排发送队列；
  * 未受影响的链路、流与消息完整沿用上一版结果。
"""
from __future__ import annotations

import math

import numpy as np

from .adjudicate import adjudicate_flow
from .bandwidth import estimate_link
from .congestion import build_path_series, simulate_flow
from .model import FLOWS, STATIONS, generate_messages, generate_samples
from .pacing import pace_flow
from .pipeline import Config, Results

INF = math.inf


def _first_diff(a: np.ndarray, b: np.ndarray) -> float:
    """首个差异下标（NaN 感知），无差异返回 inf。"""
    if a.dtype == bool:
        diff = a != b
    else:
        both_nan = np.isnan(a) & np.isnan(b)
        diff = (~both_nan) & (a != b)
    idx = np.nonzero(diff)[0]
    return float(idx[0]) if idx.size else INF


def _splice(old: np.ndarray, new: np.ndarray, t0: int) -> np.ndarray:
    out = old.copy()
    out[t0:] = new[t0:]
    return out


def _est_t0(prev_est: dict, diffs: tuple) -> int | None:
    """估计重算起始秒：带宽或时延采样变化时取首个差异秒；仅丢包变化或
    完全无变化时无需重算估计，返回 None。"""
    cand = [d for d in diffs[:2] if not math.isinf(d)]
    if not cand:
        return None
    return int(min(cand))


def incremental_compute(prev: Results, new_cfg: Config) -> tuple:
    """基于上一版结果增量重算，返回 (新结果, 影响报告)。"""
    old_cfg = prev.config
    horizon = new_cfg.horizon
    new_events = new_cfg.resolved_events()
    new_samples = generate_samples(new_events, horizon, new_cfg.seed)

    # 1. 链路采样差异（首个差异秒，inf 表示无差异）
    sample_diff = {}
    for lid, s in new_samples.items():
        p = prev.samples[lid]
        sample_diff[lid] = (
            _first_diff(p.bw, s.bw),
            _first_diff(p.rtt, s.rtt),
            _first_diff(p.loss, s.loss),
        )

    # 2. 带宽估计：估计参数变化 -> 全链路 t=0 重算；否则仅采样变化链路增量重算
    est_params_changed = (
        old_cfg.est_window != new_cfg.est_window
        or old_cfg.spike_factor != new_cfg.spike_factor
        or old_cfg.spike_baseline != new_cfg.spike_baseline
    )
    estimates = {}
    affected_links = {}
    for lid, s in new_samples.items():
        if est_params_changed:
            t0 = 0
        else:
            t0 = _est_t0(prev.estimates[lid], sample_diff[lid])
            if t0 is None:
                estimates[lid] = prev.estimates[lid]
                continue
        est, flag, lo, hi = estimate_link(
            s.bw, s.rtt, new_cfg.est_window, new_cfg.spike_factor,
            new_cfg.spike_baseline, t0=t0,
        )
        prev_est = prev.estimates[lid]
        estimates[lid] = {
            "est": _splice(prev_est["est"], est, t0),
            "flag": _splice(prev_est["flag"], flag, t0),
            "win_lo": lo,
            "win_hi": hi,
        }
        affected_links[lid] = t0

    # 3. 估计结果差异 -> 每条链路首个变化秒
    est_change_t0 = {}
    for lid in estimates:
        t_est = _first_diff(prev.estimates[lid]["est"], estimates[lid]["est"])
        flag_idx = np.nonzero(prev.estimates[lid]["flag"] != estimates[lid]["flag"])[0]
        t_flag = float(flag_idx[0]) if flag_idx.size else INF
        est_change_t0[lid] = min(t_est, t_flag)

    # 4. 逐流确定受影响范围并重算
    cc_changed = old_cfg.congestion != new_cfg.congestion
    new_messages = generate_messages(new_events, horizon)
    prev_by_station = {s: [] for s in STATIONS}
    new_by_station = {s: [] for s in STATIONS}
    for m in prev.messages:
        prev_by_station[m.station].append(m)
    for m in new_messages:
        new_by_station[m.station].append(m)

    traces, records, sent = {}, {}, {}
    affected_stations = []
    affected_messages = set()
    for station in STATIONS:
        path = FLOWS[station]
        flow_t0 = INF
        if cc_changed:
            flow_t0 = 0
        else:
            for lid in path:
                cand = [est_change_t0[lid], sample_diff[lid][1], sample_diff[lid][2]]
                cand = [c for c in cand if not math.isinf(c)]
                if cand:
                    flow_t0 = min(flow_t0, min(cand))

        prev_trace = prev.traces[station]
        if math.isinf(flow_t0):
            trace = prev_trace
        else:
            t0 = int(flow_t0)
            if t0 == 0:
                state = None
            else:
                state = {
                    "cwnd": float(prev_trace["cwnd"][t0]),
                    "ssthresh": float(prev_trace["ssthresh"][t0]),
                    "phase": prev_trace["phase"][t0],
                    "consec": int(prev_trace["consec"][t0]),
                    "rec_until": int(prev_trace["rec_until"][t0]),
                    "last_bw": float(prev_trace["bw_used"][t0 - 1]),
                    "last_rtt_ms": float(prev_trace["rtt_used"][t0 - 1]),
                }
            path_bw, path_rtt, path_loss = build_path_series(
                estimates, new_samples, path, horizon
            )
            fresh = simulate_flow(
                path_bw, path_rtt, path_loss, new_cfg.congestion, t0=t0, state=state
            )
            trace = {}
            for key in ("cwnd", "ssthresh", "inflight", "rate", "bw_used", "rtt_used",
                        "phase", "binding", "consec", "rec_until"):
                trace[key] = _splice(prev_trace[key], fresh[key], t0)
            trace["path_bw"] = _splice(prev_trace["path_bw"], path_bw, t0)
            trace["path_rtt"] = _splice(prev_trace["path_rtt"], path_rtt, t0)
            trace["path_loss"] = _splice(prev_trace["path_loss"], path_loss, t0)
            trace["final_state"] = fresh["final_state"]
        traces[station] = trace

        # 5. 消息集合变化
        prev_msgs = prev_by_station[station]
        new_msgs = new_by_station[station]
        msg_t0 = INF
        if [m.mid for m in prev_msgs] != [m.mid for m in new_msgs]:
            prev_keys = {(m.station, m.release, m.size_bytes) for m in prev_msgs}
            new_keys = {(m.station, m.release, m.size_bytes) for m in new_msgs}
            changed = prev_keys.symmetric_difference(new_keys)
            msg_t0 = min(k[1] for k in changed)
            prev_prefix = {m.mid for m in prev_msgs if m.release < msg_t0}
            new_prefix = {m.mid for m in new_msgs if m.release < msg_t0}
            if prev_prefix != new_prefix:
                msg_t0 = 0  # t0 前消息 id 无法对齐 -> 该流从头重排

        pace_t0 = min(flow_t0, msg_t0)
        if math.isinf(pace_t0):
            records[station] = prev.records[station]
            sent[station] = prev.sent[station]
            continue

        t0 = int(pace_t0)
        prev_recs = prev.records[station]
        prev_sent = prev.sent[station]
        done = frozenset(
            mid for mid, r in prev_recs.items() if r["completion"] <= t0
        )
        carry = None
        new_ids = {m.mid for m in new_msgs}
        for mid, r in prev_recs.items():
            if (
                r["start"] < t0
                and r["completion"] > t0
                and r.get("bind_bytes")
                and mid in new_ids
            ):
                msg = next(m for m in new_msgs if m.mid == mid)
                sent_before = sum(
                    v for k, v in r["segments"].items() if int(k) < t0
                )
                remaining = msg.size_bytes - float(sent_before)
                carry = (msg, remaining, r["start"])
        fresh_recs, fresh_sent = pace_flow(
            new_msgs, trace["rate"], trace["binding"], t0=t0, carry=carry, done=done
        )
        merged = {
            mid: r for mid, r in prev_recs.items() if mid in done and mid in new_ids
        }
        merged.update(fresh_recs)
        records[station] = merged
        s = prev_sent.copy()
        s[t0:] = fresh_sent[t0:]
        sent[station] = s

        affected_stations.append(station)
        affected_messages.update(
            mid for mid, r in merged.items()
            if mid not in done or mid not in prev_recs
        )

    # 6. 时限裁决：受影响流重算，未受影响流沿用
    prev_adj_by_station = {s: [] for s in STATIONS}
    for e in prev.adjudication:
        prev_adj_by_station[e["station"]].append(e)
    adjudication = []
    for station in STATIONS:
        if station in affected_stations:
            adjudication.extend(
                adjudicate_flow(
                    station, new_by_station[station], records[station],
                    traces[station], estimates, new_cfg.business_limit_s, horizon,
                )
            )
        else:
            adjudication.extend(prev_adj_by_station[station])

    results = Results(
        new_cfg, new_samples, estimates, traces, new_messages, records, sent, adjudication
    )
    report = {
        "affected_links": affected_links,
        "affected_stations": affected_stations,
        "affected_messages": sorted(affected_messages),
        "reused_stations": [s for s in STATIONS if s not in affected_stations],
        "estimation_full_recompute": est_params_changed,
        "congestion_params_changed": cc_changed,
    }
    return results, report
