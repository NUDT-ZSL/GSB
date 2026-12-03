"""站场拓扑、车列到发事件与确定性链路采样生成（业务要求 1）。

拓扑：
    S1 --L1-- EX1 --L5-- DC
    S2 --L2-- EX1 --L5-- DC
    S3 --L3-- EX2 --L6-- DC
    S4 --L4-- EX2 --L6-- DC

每条链路按秒输出 (bandwidth_mbps, rtt_ms, loss_flag)，缺失采样以 NaN 表示。
采样由车列编组（cars）、装载清单（manifest_rows）与到发事件（start/duration）
确定性驱动：同一 (events, horizon, seed) 必然得到同一采样序列。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MSS_BYTES = 1460


@dataclass(frozen=True)
class Link:
    lid: str
    src: str
    dst: str
    capacity_mbps: float
    base_rtt_ms: float


LINKS = [
    Link("L1", "S1", "EX1", 100.0, 18.0),
    Link("L2", "S2", "EX1", 80.0, 22.0),
    Link("L3", "S3", "EX2", 60.0, 25.0),
    Link("L4", "S4", "EX2", 30.0, 20.0),
    Link("L5", "EX1", "DC", 150.0, 12.0),
    Link("L6", "EX2", "DC", 120.0, 14.0),
]
LINK_BY_ID = {link.lid: link for link in LINKS}
STATIONS = ["S1", "S2", "S3", "S4"]
# 每个站场一条到调度中心的上报流，路径为链路 id 序列
FLOWS = {
    "S1": ["L1", "L5"],
    "S2": ["L2", "L5"],
    "S3": ["L3", "L6"],
    "S4": ["L4", "L6"],
}


@dataclass(frozen=True)
class TrainEvent:
    """车列到发事件。cars=编组车辆数，manifest_rows=装载清单行数。"""

    eid: str
    station: str
    kind: str  # "arrival" | "departure"
    start: int
    duration: int
    cars: int
    manifest_rows: int
    jumbo: bool = False  # True 时生成一条整车确报大报文
    msg_count: int = 0   # >0 时覆盖默认报文条数公式
    msg_size: int = 0    # >0 时覆盖默认报文尺寸公式

    @property
    def load_mbps(self) -> float:
        """事件在途经链路上占用的背景上报带宽（确定性公式）。"""
        return self.cars * 0.9 + self.manifest_rows * 0.15


@dataclass(frozen=True)
class Message:
    mid: str
    station: str
    release: int  # 业务产生时刻（秒）
    size_bytes: int


def default_events() -> list[TrainEvent]:
    """基线确定性事件集，覆盖带宽骤降、丢包突发、多站场并发拥塞等场景。"""
    return [
        TrainEvent("EV1", "S1", "arrival", 85, 20, 24, 60),      # 叠加 L1 时延突增
        TrainEvent("EV2", "S3", "arrival", 118, 66, 40, 160),    # 叠加 L3 带宽骤降
        TrainEvent("EV3", "S2", "departure", 190, 70, 30, 140,
                   msg_count=20, msg_size=700_000),               # 叠加 L2 丢包突发
        TrainEvent("EV4", "S4", "arrival", 146, 18, 20, 50),     # 叠加 L4 采样缺失
        TrainEvent("EV5", "S1", "departure", 240, 40, 20, 60),   # 多站场并发拥塞
        TrainEvent("EV6", "S2", "arrival", 244, 36, 20, 60),
        TrainEvent("EV7", "S3", "departure", 248, 32, 28, 95),
        TrainEvent("EV8", "S4", "arrival", 170, 5, 50, 400, jumbo=True),  # 整车确报
    ]


# 人工构造的场景注入（确定性样本的一部分）
SCENARIO_INJECTIONS = [
    {"kind": "capacity_drop", "link": "L3", "start": 120, "end": 180, "factor": 0.5},
    {"kind": "loss_burst", "link": "L2", "start": 195, "end": 262},
    {"kind": "rtt_spike", "link": "L1", "start": 90, "end": 100, "factor": 4.0},
    {"kind": "missing", "link": "L4", "start": 150, "end": 156},
]


@dataclass
class LinkSample:
    lid: str
    bw: np.ndarray    # Mbps，NaN 表示采样缺失
    rtt: np.ndarray   # ms，NaN 表示采样缺失
    loss: np.ndarray  # bool，丢包标记


def generate_samples(events: list[TrainEvent], horizon: int, seed: int) -> dict[str, LinkSample]:
    """生成各链路逐秒采样。随机噪声先于事件负载抽取，保证事件增减不影响
    未涉及区段的采样值（增量重算依赖该性质）。"""
    rng = np.random.default_rng(seed)
    samples: dict[str, LinkSample] = {}
    for link in LINKS:
        cap = link.capacity_mbps
        background = float(rng.uniform(0.08, 0.25)) * cap
        noise_bw = rng.normal(0.0, 0.3, horizon)
        noise_rtt = rng.normal(0.0, 1.0, horizon)
        loss_draw = rng.uniform(0.0, 1.0, horizon)

        load = np.zeros(horizon)
        for ev in events:
            if link.lid in FLOWS[ev.station]:
                end = min(horizon, ev.start + ev.duration)
                load[ev.start:end] += ev.load_mbps

        cap_eff = np.full(horizon, cap)
        rtt_factor = np.ones(horizon)
        force_loss = np.zeros(horizon, dtype=bool)
        missing = np.zeros(horizon, dtype=bool)
        for inj in SCENARIO_INJECTIONS:
            if inj["link"] != link.lid:
                continue
            s, e = inj["start"], min(horizon, inj["end"])
            if inj["kind"] == "capacity_drop":
                cap_eff[s:e] = cap * inj["factor"]
            elif inj["kind"] == "loss_burst":
                force_loss[s:e] = True
            elif inj["kind"] == "rtt_spike":
                rtt_factor[s:e] = inj["factor"]
            elif inj["kind"] == "missing":
                missing[s:e] = True

        util = (background + load) / np.maximum(cap_eff, 1e-9)
        bw = np.maximum(cap_eff - background - load + noise_bw, 0.5)
        rtt = np.maximum(link.base_rtt_ms + 90.0 * np.clip(util, 0.0, 1.5) ** 2 + noise_rtt, 1.0)
        rtt = rtt * rtt_factor
        loss = (loss_draw < np.where(util > 0.9, 0.06, 0.003)) | force_loss

        bw = np.where(missing, np.nan, bw)
        rtt = np.where(missing, np.nan, rtt)
        samples[link.lid] = LinkSample(link.lid, bw, rtt, loss)
    return samples


def generate_messages(events: list[TrainEvent], horizon: int) -> list[Message]:
    """由编组/装载清单/到发事件生成各站场上报消息（业务时刻即 release）。"""
    msgs: list[Message] = []
    seq = 0

    def next_id() -> str:
        nonlocal seq
        mid = f"M{seq:04d}"
        seq += 1
        return mid

    # 基线周期上报：每站每 10 秒一条 64KB 状态报文
    for station in STATIONS:
        for t in range(0, horizon, 10):
            msgs.append(Message(next_id(), station, t, 64_000))

    for ev in events:
        if ev.jumbo:
            # 整车确报大报文：装载清单每行折算 400KB
            msgs.append(Message(next_id(), ev.station, ev.start + 1, ev.manifest_rows * 400_000))
            continue
        n = ev.msg_count if ev.msg_count > 0 else 4 + ev.cars // 5
        size = ev.msg_size if ev.msg_size > 0 else 20_000 + ev.manifest_rows * 4_000
        for k in range(n):
            release = ev.start + (k * ev.duration) // n
            if release < horizon:
                msgs.append(Message(next_id(), ev.station, release, size))

    msgs.sort(key=lambda m: (m.release, m.mid))
    return msgs
