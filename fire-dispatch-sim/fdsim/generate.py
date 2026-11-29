"""固定种子样本生成：接警流水、链路拓扑、健康采样、策略声明。

种子固定时输出完全确定，可本地稳定复现。样本中刻意注入：
  - 1 起缺失时刻警情、1 起倒序时刻警情（供异常识别）
  - 无线集群与图传通道的劣化区间（供瓶颈归因）
  - 视界末端图传持续劣化（供未完成警情清单）
"""

import json
import os
import random

from .loader import LINKS

PERIOD = 60
STEPS = 400  # 视界 24000 秒

RADIO_DEGRADED = (6000, 7200)      # 无线集群劣化区间（秒）
VIDEO_DEGRADED = (10000, 12000)    # 图传通道劣化区间（秒）
VIDEO_TAIL_DEGRADED = (23800, 24000)  # 视界末端图传深度劣化


def _degrade(series, t0, t1, rng, lo, hi):
    for step in range(t0 // PERIOD, t1 // PERIOD):
        series[step] = rng.randint(lo, hi)


def _gen_health(rng):
    samples = {link: [rng.randint(80, 100) for _ in range(STEPS)] for link in LINKS}
    _degrade(samples["radio_trunk"], *RADIO_DEGRADED, rng, 30, 45)
    _degrade(samples["video_channel"], *VIDEO_DEGRADED, rng, 25, 40)
    _degrade(samples["video_channel"], *VIDEO_TAIL_DEGRADED, rng, 5, 15)
    _degrade(samples["dispatch_server"], 3000, 3600, rng, 50, 65)
    return {"period": PERIOD, "samples": samples}


def _overlaps(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0) > 0


def _gen_incidents(rng):
    districts = ["城东", "城西", "城南", "城北", "高新"]
    levels = ["A"] * 3 + ["B"] * 7 + ["C"] * 6
    incidents = []
    # 三个到达簇，制造局部积压
    arrivals = sorted(
        [rng.randint(600, 9000) for _ in range(18)]
        + [rng.randint(9500, 16000) for _ in range(18)]
        + [rng.randint(16500, 23400) for _ in range(11)]
    )
    for idx, t_receive in enumerate(arrivals, start=1):
        level = levels[rng.randrange(len(levels))]
        intake = rng.randint(40, 150)
        dispatch = rng.randint(20, 90)
        station = rng.randint(30, 120)
        feedback = rng.randint(60, 200)
        t_intake = t_receive + intake
        t_dispatch = t_intake + dispatch
        t_station = t_dispatch + station
        # 与劣化区间重叠的分段额外耗时，使归因可验证
        if _overlaps(t_dispatch, t_station, *RADIO_DEGRADED):
            station += rng.randint(150, 400)
            t_station = t_dispatch + station
        t_feedback = t_station + feedback
        if _overlaps(t_station, t_feedback, *VIDEO_DEGRADED):
            feedback += rng.randint(200, 500)
            t_feedback = t_station + feedback
        incidents.append(
            {
                "id": "J%04d" % idx,
                "level": level,
                "district": districts[rng.randrange(len(districts))],
                "t_receive": t_receive,
                "t_intake_done": t_intake,
                "t_dispatch_sent": t_dispatch,
                "t_station_recv": t_station,
                "t_feedback_est": t_feedback,
            }
        )
    # 视界末端 1 起警情：图传段进入持续劣化区，仿真视界内无法完成
    tail = {
        "id": "J%04d" % (len(incidents) + 1),
        "level": "B",
        "district": "高新",
        "t_receive": 23850,
        "t_intake_done": 23910,
        "t_dispatch_sent": 23950,
        "t_station_recv": 24010,
        "t_feedback_est": 24160,
    }
    incidents.append(tail)
    # 注入结构化异常：缺失时刻 + 倒序时刻
    incidents[6]["t_feedback_est"] = None
    incidents[12]["t_dispatch_sent"] = incidents[12]["t_intake_done"] - 30
    return {"incidents": incidents}


def _gen_topology():
    return {
        "links": list(LINKS),
        "segments": {
            "intake": {"links": ["intake_console"], "capacity_ref": 120},
            "dispatch": {"links": ["dispatch_server"], "capacity_ref": 60},
            "station_recv": {
                "links": ["radio_trunk", "vehicle_terminal"],
                "capacity_ref": 90,
            },
            "feedback": {"links": ["video_channel"], "capacity_ref": 180},
        },
    }


def _gen_policy():
    return {
        "time_limits": {"A": 600, "B": 900, "C": 1800},
        "health_threshold": 60,
        "health_window": 3,
        "degrade_factor": 1.5,
        "divert_ratio": 0.3,
        "capacity": {"intake": 4, "dispatch": 5, "station_recv": 4, "feedback": 3},
        "backup_capacity": 3,
        "trigger": {"degraded_intervals": 2, "overtime_incidents": 3},
        "adjustment": {
            "effective_from": 10000,
            "effective_to": 12000,
            "time_limits": {"A": 500},
            "degrade_factor": 2.0,
        },
    }


def generate(out_dir, seed):
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)
    files = {
        "incidents.json": _gen_incidents(rng),
        "topology.json": _gen_topology(),
        "health.json": _gen_health(rng),
        "policy.json": _gen_policy(),
    }
    written = []
    for name, payload in files.items():
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        written.append(path)
    return written
