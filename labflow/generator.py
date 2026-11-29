"""固定种子生成仪器/网关台账、上报序列、健康分与维护故障事件。"""

from __future__ import annotations

import random

SEED = 20261130
HORIZON = 48


def generate_scenario(seed: int = SEED) -> dict:
    rng = random.Random(seed)
    horizon = HORIZON

    aggnodes = [
        {"agg_node_id": "AGG-A", "buffer_cap": 260, "service_rate": 38},
        {"agg_node_id": "AGG-B", "buffer_cap": 220, "service_rate": 34},
    ]
    gateways = [
        # 主用网关
        {"gateway_id": "GW01", "agg_node_id": "AGG-A", "buffer_cap": 60,
         "service_rate": 16, "is_backup": False, "takeover_rate": 0},
        {"gateway_id": "GW02", "agg_node_id": "AGG-A", "buffer_cap": 55,
         "service_rate": 15, "is_backup": False, "takeover_rate": 0},
        {"gateway_id": "GW03", "agg_node_id": "AGG-B", "buffer_cap": 50,
         "service_rate": 14, "is_backup": False, "takeover_rate": 0},
        {"gateway_id": "GW04", "agg_node_id": "AGG-B", "buffer_cap": 48,
         "service_rate": 13, "is_backup": False, "takeover_rate": 0},
        # 备用网关
        {"gateway_id": "GWB1", "agg_node_id": "AGG-A", "buffer_cap": 70,
         "service_rate": 18, "is_backup": True, "takeover_rate": 24},
        {"gateway_id": "GWB2", "agg_node_id": "AGG-B", "buffer_cap": 14,
         "service_rate": 7, "is_backup": True, "takeover_rate": 60},
    ]

    instruments = []
    offered = {}
    observed_success = {}
    observed_delay = {}
    primary = ["GW01", "GW02", "GW03", "GW04"]
    periods = [2, 3, 4, 6]
    importance_cycle = [3, 2, 1]
    seq = 0
    for gateway_index, gid in enumerate(primary):
        for offset in range(6):
            seq += 1
            iid = f"INS-{seq:03d}"
            period = periods[(gateway_index + offset) % len(periods)]
            payload = 3 + (seq % 3)
            instruments.append({
                "instrument_id": iid,
                "gateway_id": gid,
                "period": period,
                "importance": importance_cycle[offset % 3],
                "payload": payload,
            })
            series = []
            for slot in range(horizon):
                if slot % period == 0:
                    qty = payload + rng.choice([0, 0, 0, 1])
                    series.append(qty)
                else:
                    series.append(0)
            offered[iid] = series
            observed_success[iid] = list(series)
            observed_delay[iid] = [0] * horizon

    # --- 工程化事件 1：GW01 仪器 INS-001 在时隙 12-15 上报突增 ---
    for slot in range(12, 16):
        offered["INS-001"][slot] = 22 if slot % 2 == 0 else 14

    # --- 工程化事件 2：GW02 处理能力下降（健康分走低，时隙 20-26）---
    health_gateway = {gw["gateway_id"]: [100] * horizon for gw in gateways}
    for slot in range(20, 27):
        health_gateway["GW02"][slot] = 45

    # --- 工程化事件 3：AGG-A 回压（服务能力下降，时隙 28-34）---
    health_agg = {node["agg_node_id"]: [100] * horizon for node in aggnodes}
    for slot in range(28, 35):
        health_agg["AGG-A"][slot] = 35
    # 同时抬高 GW01/GW02 上报，保证汇聚入口有持续负载。
    for slot in range(28, 35):
        if offered["INS-002"][slot] == 0:
            offered["INS-002"][slot] = 8
        if offered["INS-008"][slot] == 0:
            offered["INS-008"][slot] = 8

    # --- 工程化事件 4：GW03 离线（切换窗口短，恢复后可补传）---
    events = [
        {"event_id": "EVT-001", "gateway_id": "GW03", "start_slot": 10,
         "end_slot": 11, "cause": "MAINTENANCE"},
        # --- 工程化事件 5：GW04 离线较久，制造超出补传窗的缺口 ---
        {"event_id": "EVT-002", "gateway_id": "GW04", "start_slot": 30,
         "end_slot": 38, "cause": "FAULT"},
    ]

    # 让 GW04 仪器采样落在离线窗口，保证缺口存在。
    for iid in ("INS-019", "INS-020", "INS-021"):
        for slot in range(30, 39):
            if offered[iid][slot] == 0:
                offered[iid][slot] = instruments[int(iid.split("-")[1]) - 1]["payload"]
    # 抬高 GW04 改接窗口负载，使容量受限的备用网关在缓冲上限内无法完全承接。
    for iid in ("INS-019", "INS-020", "INS-021", "INS-022"):
        for slot in range(32, 39):
            offered[iid][slot] = max(offered[iid][slot], 9)

    # 重新生成成功/时延参考序列（保守：成功量不超过上报量）。
    for iid in offered:
        observed_success[iid] = [max(0, value - rng.choice([0, 0, 1]))
                                 for value in offered[iid]]
        observed_delay[iid] = [rng.choice([0, 0, 1, 2]) if value else 0
                               for value in offered[iid]]

    return {
        "seed": seed,
        "horizon": horizon,
        "aggnodes": aggnodes,
        "gateways": gateways,
        "instruments": instruments,
        "offered": offered,
        "observed_success": observed_success,
        "observed_delay": observed_delay,
        "health_gateway": health_gateway,
        "health_agg": health_agg,
        "events": events,
    }


def default_policy() -> dict:
    return {
        "switch_window": 2,
        "retransmit_window": 2,
        "surge_ratio": 1.5,
        "health_floor": 80,
        "health_window": 3,
        "baseline_window": 6,
        "overrides": {},
        "tweaks": [
            {"param": "takeover_rate", "gateway_id": "GWB1", "value": 30},
            {"param": "retransmit_window", "value": 3},
        ],
    }

