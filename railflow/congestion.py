"""拥塞窗口逐秒推进（业务要求 3）：慢启动 / 拥塞避免 / 快速恢复。

声明口径（每秒 t 的处理顺序，主实现与参考实现严格一致）：
  1. 路径带宽 = 各跳估计带宽的最小值；任一跳不可判定 -> 沿用最后有效值，
     从未有效 -> 0。路径 RTT = 各跳 RTT 之和，缺失时沿用最后有效值。
  2. 发送速率 = min(路径带宽, cwnd*MSS/RTT)（比特/秒）；
     当秒确认字节 = 速率/8，在途字节 = min(cwnd*MSS, 速率*RTT/8)。
  3. 记录秒 t 的状态（cwnd/ssthresh/phase/inflight 为当秒使用值）。
  4. 丢包反馈（任一跳丢包且速率>0）：
       - 连续丢包 >= timeout_thresh        -> 超时回退：ssthresh=max(beta*cwnd,2)，
                                              cwnd=1，进入慢启动；
       - 否则非快速恢复中                  -> 快速恢复：ssthresh=max(beta*cwnd,2)，
                                              cwnd=ssthresh+3，保持 recovery_hold 秒；
       - 快速恢复中再次丢包                -> cwnd += 1（重复确认膨胀）。
  5. 正常确认：慢启动 cwnd += acked/MSS（指数），cwnd>=ssthresh 转拥塞避免；
     拥塞避免 cwnd += (acked/MSS)/cwnd（线性）；快速恢复期满 cwnd 降为 ssthresh。
     cwnd 上限 max_cwnd。
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

SS = "slow_start"
CA = "congestion_avoidance"
FR = "fast_recovery"

DEFAULT_RTT_MS = 30.0


@dataclass(frozen=True)
class CongestionParams:
    mss: int = 1460
    init_cwnd: float = 10.0
    init_ssthresh: float = 64.0
    max_cwnd: float = 256.0
    beta: float = 0.5            # 回退幅度：ssthresh = beta * cwnd
    recovery_hold: int = 3       # 快速恢复保持秒数
    timeout_thresh: int = 4      # 连续丢包多少秒判超时

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "CongestionParams":
        return CongestionParams(**d)


def build_path_series(
    estimates: dict[str, dict],
    samples: dict,
    path: list[str],
    horizon: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """聚合路径上各跳：path_bw（任一跳 NaN 则 NaN）、path_rtt（求和）、path_loss（任一）。"""
    est_stack = np.vstack([estimates[lid]["est"] for lid in path])
    rtt_stack = np.vstack([samples[lid].rtt for lid in path])
    loss_stack = np.vstack([samples[lid].loss for lid in path])
    path_bw = est_stack.min(axis=0)          # NaN 传播：任一跳缺失 -> NaN
    path_rtt = rtt_stack.sum(axis=0)         # NaN 传播
    path_loss = loss_stack.any(axis=0)
    return path_bw, path_rtt, path_loss


def initial_state(params: CongestionParams) -> dict:
    return {
        "cwnd": params.init_cwnd,
        "ssthresh": params.init_ssthresh,
        "phase": SS,
        "consec": 0,
        "rec_until": -1,
        "last_bw": 0.0,
        "last_rtt_ms": DEFAULT_RTT_MS,
    }


def simulate_flow(
    path_bw: np.ndarray,
    path_rtt_ms: np.ndarray,
    path_loss: np.ndarray,
    params: CongestionParams,
    t0: int = 0,
    state: dict | None = None,
) -> dict:
    """逐秒推进拥塞窗口。支持从 t0 携带 state 续算（增量重算用）。
    返回逐秒数组：cwnd/ssthresh/phase/inflight/rate/binding 及重启所需内部状态。"""
    T = path_bw.shape[0]
    cwnd_a = np.zeros(T)
    ssthresh_a = np.zeros(T)
    inflight_a = np.zeros(T)
    rate_a = np.zeros(T)
    bw_used_a = np.zeros(T)
    rtt_used_a = np.zeros(T)
    phase_a = np.full(T, "", dtype=object)
    binding_a = np.full(T, "", dtype=object)
    consec_a = np.zeros(T, dtype=np.int64)
    rec_until_a = np.full(T, -1, dtype=np.int64)

    st = dict(state) if state is not None else initial_state(params)
    cwnd = float(st["cwnd"])
    ssthresh = float(st["ssthresh"])
    phase = st["phase"]
    consec = int(st["consec"])
    rec_until = int(st["rec_until"])
    last_bw = float(st["last_bw"])
    last_rtt_ms = float(st["last_rtt_ms"])

    for t in range(t0, T):
        b = path_bw[t]
        if not math.isnan(b):
            last_bw = float(b)
        r = path_rtt_ms[t]
        if not math.isnan(r):
            last_rtt_ms = float(r)
        rtt_s = last_rtt_ms / 1000.0
        win_bps = cwnd * params.mss * 8.0 / rtt_s
        bw_bps = last_bw * 1e6
        rate = bw_bps if bw_bps < win_bps else win_bps
        delivered = rate / 8.0  # 当秒确认字节（greedy 源口径）
        inflight = cwnd * params.mss
        if rate * rtt_s / 8.0 < inflight:
            inflight = rate * rtt_s / 8.0
        binding = "bandwidth" if bw_bps <= win_bps else "window"

        cwnd_a[t] = cwnd
        ssthresh_a[t] = ssthresh
        inflight_a[t] = inflight
        rate_a[t] = rate / 8.0  # 输出字节/秒，供发送调度直接使用
        bw_used_a[t] = last_bw
        rtt_used_a[t] = last_rtt_ms
        phase_a[t] = phase
        binding_a[t] = binding
        consec_a[t] = consec
        rec_until_a[t] = rec_until

        loss = bool(path_loss[t]) and rate > 0.0
        if loss:
            consec += 1
            if consec >= params.timeout_thresh:
                ssthresh = cwnd * params.beta
                if ssthresh < 2.0:
                    ssthresh = 2.0
                cwnd = 1.0
                phase = SS
                consec = 0
                rec_until = -1
            elif phase != FR:
                ssthresh = cwnd * params.beta
                if ssthresh < 2.0:
                    ssthresh = 2.0
                cwnd = ssthresh + 3.0
                phase = FR
                rec_until = t + params.recovery_hold
            else:
                cwnd += 1.0
        else:
            consec = 0
            if phase == FR:
                if t >= rec_until:
                    cwnd = ssthresh
                    phase = CA
            if phase == SS:
                cwnd += delivered / params.mss
                if cwnd >= ssthresh:
                    phase = CA
            elif phase == CA:
                cwnd += (delivered / params.mss) / (cwnd if cwnd > 1.0 else 1.0)
            if cwnd > params.max_cwnd:
                cwnd = params.max_cwnd

    return {
        "cwnd": cwnd_a,
        "ssthresh": ssthresh_a,
        "inflight": inflight_a,
        "rate": rate_a,
        "bw_used": bw_used_a,
        "rtt_used": rtt_used_a,
        "phase": phase_a,
        "binding": binding_a,
        "consec": consec_a,
        "rec_until": rec_until_a,
        "final_state": {
            "cwnd": cwnd,
            "ssthresh": ssthresh,
            "phase": phase,
            "consec": consec,
            "rec_until": rec_until,
            "last_bw": last_bw,
            "last_rtt_ms": last_rtt_ms,
        },
    }
