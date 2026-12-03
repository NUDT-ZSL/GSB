"""时限裁决与瓶颈归因（业务要求 5）。

声明口径（对超时消息，按顺序裁定）：
  1. 瓶颈跳 = 完成时刻 t_c 路径上估计带宽最小的一跳（不可判定跳置后）；
  2. 若瓶颈跳物理容量 < 业务需求速率（报文大小/时限） -> 链路容量不足；
  3. 否则若发送主要受窗口约束，且报文传输区间 [start, t_c] 内发生过窗口回退
     （出现快速恢复阶段，或 cwnd 单秒跌去一半以上） -> 窗口回退；
  4. 否则 -> 带宽估计过低（可用带宽被背景/事件负载挤占）。
"""
from __future__ import annotations

import math

from .congestion import FR
from .model import FLOWS, LINK_BY_ID, Message

CAUSE_BW = "带宽估计过低"
CAUSE_WINDOW = "窗口回退"
CAUSE_CAPACITY = "链路容量不足"
CAUSE_UNDECIDABLE = "不可判定"


def adjudicate_flow(
    station: str,
    messages: list[Message],
    records: dict,
    trace: dict,
    estimates: dict,
    business_limit_s: float,
    horizon: int,
) -> list:
    """对一条流的全部消息做时限裁决，返回裁决条目（含超时归因）。"""
    path = FLOWS[station]
    out = []
    for msg in messages:
        rec = records[msg.mid]
        deadline = msg.release + business_limit_s
        comp = rec["completion"]
        on_time = bool(comp <= deadline)
        entry = {
            "mid": msg.mid,
            "station": station,
            "release": msg.release,
            "deadline": deadline,
            "completion": comp,
            "on_time": on_time,
            "bottleneck_link": None,
            "cause": None,
            "evidence": None,
        }
        if not on_time:
            t_c = min(int(comp), horizon - 1) if math.isfinite(comp) else horizon - 1
            hop, hop_est = _bottleneck_hop(path, estimates, t_c)
            required_bps = msg.size_bytes * 8.0 / business_limit_s
            dom_binding = _dominant_binding(rec)
            backoff = _backoff_in_interval(trace, rec["start"], t_c)
            evidence = {
                "t_c": t_c,
                "hop_est_mbps": hop_est,
                "hop_capacity_mbps": LINK_BY_ID[hop].capacity_mbps if hop else None,
                "required_mbps": required_bps / 1e6,
                "dominant_binding": dom_binding,
                "cwnd_at_tc": float(trace["cwnd"][t_c]),
                "ssthresh_at_tc": float(trace["ssthresh"][t_c]),
                "phase_at_tc": trace["phase"][t_c],
                "window_backoff": backoff,
            }
            if hop is None:
                cause = CAUSE_UNDECIDABLE
            elif LINK_BY_ID[hop].capacity_mbps * 1e6 < required_bps:
                cause = CAUSE_CAPACITY
            elif dom_binding == "window" and backoff:
                cause = CAUSE_WINDOW
            else:
                cause = CAUSE_BW
            entry["bottleneck_link"] = hop
            entry["cause"] = cause
            entry["evidence"] = evidence
        out.append(entry)
    return out


def _bottleneck_hop(path: list, estimates: dict, t_c: int):
    best, best_val = None, math.inf
    for lid in path:
        v = estimates[lid]["est"][t_c]
        if math.isnan(v):
            continue
        if v < best_val:
            best, best_val = lid, float(v)
    return best, (best_val if best is not None else None)


def _dominant_binding(rec: dict) -> str:
    bind = rec.get("bind_bytes") or {}
    if not bind:
        return "bandwidth"
    return max(bind.items(), key=lambda kv: kv[1])[0]


def _backoff_in_interval(trace: dict, start: int, t_c: int) -> bool:
    phases = trace["phase"][start: t_c + 1]
    if any(p == FR for p in phases):
        return True
    cwnd = trace["cwnd"][max(0, start - 1): t_c + 1]
    for i in range(1, len(cwnd)):
        if cwnd[i] < 0.5 * cwnd[i - 1]:
            return True
    return False
