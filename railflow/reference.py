"""独立参考实现（业务要求 8）：纯 Python 标量实现，不依赖 NumPy 向量化路径，
用于与主实现逐秒交叉核对带宽估计与拥塞窗口。

口径与 railflow/bandwidth.py、railflow/congestion.py 的声明完全一致，
但代码结构独立（显式循环 + 状态机类），差异即实现缺陷。
"""
from __future__ import annotations

import math
import statistics

SS = "slow_start"
CA = "congestion_avoidance"
FR = "fast_recovery"
DEFAULT_RTT_MS = 30.0


def ref_estimate_link(bw, rtt, window, spike_factor=2.0, baseline_span=30):
    """逐秒滑动窗口最小滤波（参考实现）。返回 (est, flag) 两个 list。"""
    T = len(bw)
    est = [math.nan] * T
    flag = [""] * T
    for t in range(T):
        lo = max(0, t - window + 1)
        vals = [bw[i] for i in range(lo, t + 1) if not math.isnan(bw[i])]
        if not vals:
            flag[t] = "undecidable"
            continue
        e = min(vals)
        mark = "ok"
        rt = rtt[t]
        if not math.isnan(rt):
            base = [
                rtt[i] for i in range(max(0, t - baseline_span), t)
                if not math.isnan(rtt[i])
            ]
            if base and rt > spike_factor * statistics.median(base):
                e *= 0.5
                mark = "rtt_spike"
        est[t] = e
        flag[t] = mark
    return est, flag


class RefRenoFlow:
    """Reno 风格逐秒窗口推进状态机（参考实现）。"""

    def __init__(self, params):
        self.p = params
        self.cwnd = params.init_cwnd
        self.ssthresh = params.init_ssthresh
        self.phase = SS
        self.consec = 0
        self.rec_until = -1
        self.last_bw = 0.0
        self.last_rtt_ms = DEFAULT_RTT_MS

    def _on_loss(self, t):
        p = self.p
        self.consec += 1
        if self.consec >= p.timeout_thresh:
            self.ssthresh = max(self.cwnd * p.beta, 2.0)
            self.cwnd = 1.0
            self.phase = SS
            self.consec = 0
            self.rec_until = -1
        elif self.phase != FR:
            self.ssthresh = max(self.cwnd * p.beta, 2.0)
            self.cwnd = self.ssthresh + 3.0
            self.phase = FR
            self.rec_until = t + p.recovery_hold
        else:
            self.cwnd += 1.0

    def _on_ack(self, t, delivered):
        p = self.p
        self.consec = 0
        if self.phase == FR and t >= self.rec_until:
            self.cwnd = self.ssthresh
            self.phase = CA
        if self.phase == SS:
            self.cwnd += delivered / p.mss
            if self.cwnd >= self.ssthresh:
                self.phase = CA
        elif self.phase == CA:
            self.cwnd += (delivered / p.mss) / max(self.cwnd, 1.0)
        if self.cwnd > p.max_cwnd:
            self.cwnd = p.max_cwnd

    def run(self, path_bw, path_rtt_ms, path_loss):
        """逐秒推进，返回 {cwnd, ssthresh, phase, inflight, rate} 五个 list。"""
        T = len(path_bw)
        out = {k: [None] * T for k in ("cwnd", "ssthresh", "phase", "inflight", "rate")}
        for t in range(T):
            b = path_bw[t]
            if not math.isnan(b):
                self.last_bw = b
            r = path_rtt_ms[t]
            if not math.isnan(r):
                self.last_rtt_ms = r
            rtt_s = self.last_rtt_ms / 1000.0
            win_bps = self.cwnd * self.p.mss * 8.0 / rtt_s
            bw_bps = self.last_bw * 1e6
            rate = min(bw_bps, win_bps)
            delivered = rate / 8.0
            inflight = min(self.cwnd * self.p.mss, rate * rtt_s / 8.0)

            out["cwnd"][t] = self.cwnd
            out["ssthresh"][t] = self.ssthresh
            out["phase"][t] = self.phase
            out["inflight"][t] = inflight
            out["rate"][t] = rate / 8.0

            if path_loss[t] and rate > 0.0:
                self._on_loss(t)
            else:
                self._on_ack(t, delivered)
        return out


def compare_series(name, a, b, tol=1e-9, ctx="", extra=None):
    """逐秒比对两个序列，返回差异描述列表（含时刻、上下文与所处阶段）。"""
    diffs = []
    for t, (x, y) in enumerate(zip(a, b)):
        tag = f"{name} t={t} {ctx}"
        if extra is not None:
            tag += f" 阶段={extra[t]}"
        if isinstance(x, str) or isinstance(y, str):
            if x != y:
                diffs.append(f"{tag}: {x!r} vs {y!r}")
            continue
        x_nan = isinstance(x, float) and math.isnan(x)
        y_nan = isinstance(y, float) and math.isnan(y)
        if x_nan and y_nan:
            continue
        if x_nan != y_nan or abs(x - y) > tol:
            diffs.append(f"{tag}: {x} vs {y}")
    return diffs
