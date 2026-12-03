"""发送节奏与消息调度（业务要求 4）。

每秒可发字节 = min(估计带宽, cwnd*MSS/RTT) * 1s，即拥塞模块输出的 rate[t]；
消息按业务时刻（release）排入 FIFO 队列，逐秒扣减，完成时刻允许秒级小数。
保证发送速率不超过估计带宽与窗口约束中的较小者（由 rate 的构造保证）。
"""
from __future__ import annotations

import math

import numpy as np

from .model import Message


def pace_flow(
    messages: list[Message],
    rate_bps: np.ndarray,
    binding: np.ndarray,
    t0: int = 0,
    carry: tuple | None = None,
    done: frozenset = frozenset(),
) -> tuple:
    """从 t0 开始调度。carry=(msg, remaining_bytes, orig_start) 表示 t0 时刻在途报文；
    done 为 t0 前已完成的消息 id。返回 (records, sent_bytes_per_sec)。"""
    T = rate_bps.shape[0]
    sent = np.zeros(T)
    records: dict[str, dict] = {}

    carry_id = carry[0].mid if carry else None
    pending = [m for m in messages if m.mid not in done and m.mid != carry_id]
    idx = 0
    n = len(pending)

    cur = None
    remaining = 0.0
    cur_start = 0
    if carry is not None:
        cur, remaining, cur_start = carry

    def touch(msg: Message, start: int) -> dict:
        rec = records.get(msg.mid)
        if rec is None:
            rec = {
                "mid": msg.mid,
                "station": msg.station,
                "release": msg.release,
                "size_bytes": msg.size_bytes,
                "start": start,
                "completion": math.inf,
                    "sent_bytes": 0.0,
                    "segments": {},
                "bind_bytes": {},
            }
            records[msg.mid] = rec
        return rec

    for t in range(t0, T):
        cap = rate_bps[t]  # 当秒可发字节（速率 * 1s）
        while cap > 1e-9:
            if cur is None:
                if idx < n and pending[idx].release <= t:
                    cur = pending[idx]
                    remaining = float(cur.size_bytes)
                    cur_start = t
                    idx += 1
                else:
                    break
            rec = touch(cur, cur_start)
            bind = binding[t]
            if remaining <= cap:
                r = rate_bps[t]
                rec["completion"] = float(t + remaining / r) if r > 0.0 else math.inf
                rec["bind_bytes"][bind] = rec["bind_bytes"].get(bind, 0.0) + remaining
                rec["sent_bytes"] += remaining
                rec["segments"][t] = rec["segments"].get(t, 0.0) + remaining
                sent[t] += remaining
                cap -= remaining
                cur = None
            else:
                rec["bind_bytes"][bind] = rec["bind_bytes"].get(bind, 0.0) + cap
                rec["sent_bytes"] += cap
                rec["segments"][t] = rec["segments"].get(t, 0.0) + cap
                sent[t] += cap
                remaining -= cap
                cap = 0.0

    if cur is not None:
        touch(cur, cur_start)
    for m in pending[idx:]:
        touch(m, 0)
    return records, sent
