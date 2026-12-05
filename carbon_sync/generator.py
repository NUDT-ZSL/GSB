"""固定种子确定性事件生成器（要求 6）。

使用内置确定性 LCG（不依赖第三方库、不读取系统时钟）生成观测数据载荷，
故障/恢复/链路中断/续期等关键时序由命名场景脚本显式编排，保证：
  * 同一种子重复生成的样本字节级一致；
  * 可覆盖租约临界超时、多节点同时竞选（含三级排序 tie-break）、
    故障节点恢复后重新加入、长故障窗口丢数与无协调者等情形。

每个场景写出一个目录：
    <out_root>/<scenario>/nodes.json
    <out_root>/<scenario>/lease_config.json
    <out_root>/<scenario>/events.json
    <out_root>/<scenario>/manifest.json
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

GENERATOR_VERSION = "1.0.0"
DEFAULT_SEED = 20261206

# 同一逻辑时刻内的事件稳定排序优先级（数值小者先；最终 seq 按
# (time, tie, 生成插入序) 分配，引擎再按 (time, seq) 稳定排序）。
TIE_LINK = 10
TIE_FAULT = 20
TIE_RECOVER = 30
TIE_REGISTER = 40
TIE_RENEW = 50
TIE_HEARTBEAT = 60
TIE_ARRIVAL = 70


class DeterministicLCG:
    """数值稳定的线性同余生成器，仅用于确定性数据载荷/抖动。"""

    def __init__(self, seed: int):
        self.state = int(seed) & 0xFFFFFFFF

    def next_uint(self) -> int:
        self.state = (self.state * 1103515245 + 12345) & 0x7FFFFFFF
        return self.state

    def next_int(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError("empty range")
        return low + self.next_uint() % (high - low + 1)

    def next_float(self) -> float:
        return self.next_uint() / 0x7FFFFFFF


class ScenarioBuilder:
    """收集原始事件并在 finalize 时分配全局稳定 seq。"""

    def __init__(self, name: str, seed: int):
        self.name = name
        self.seed = seed
        self.rng = DeterministicLCG(seed ^ 0x9E3779B9)
        self.raw_events: List[Dict[str, Any]] = []

    def add(self, time: int, etype: str, tie: int = 100, **fields: Any) -> None:
        event = {"time": int(time), "type": etype, "tie": int(tie)}
        event.update(fields)
        self.raw_events.append(event)

    def register(self, node: str, time: int = 0) -> None:
        self.add(time, "node_register", TIE_REGISTER, node=node)

    def renew(self, node: str, time: int, result: str) -> None:
        self.add(time, "lease_renew", TIE_RENEW, node=node, result=result)

    def heartbeat(self, node: str, time: int, result: str) -> None:
        self.add(time, "heartbeat", TIE_HEARTBEAT, node=node, result=result)

    def fault(self, node: str, time: int, reason: str = "node_crash") -> None:
        self.add(time, "node_fault", TIE_FAULT, node=node, reason=reason)

    def recover(self, node: str, time: int, reason: str = "node_recovered") -> None:
        self.add(time, "node_recover", TIE_RECOVER, node=node, reason=reason)

    def link(self, link_id: str, time: int, status: str, reason: str = "") -> None:
        self.add(time, "link_status", TIE_LINK, link=link_id, status=status, reason=reason)

    def arrival(self, shard: str, time: int, point_index: int, value: float) -> None:
        self.add(time, "data_arrival", TIE_ARRIVAL, shard=shard,
                 point_index=point_index, value=round(value, 6))

    def add_heartbeat_grid(self, nodes: List[Dict[str, Any]], cfg: Dict[str, Any],
                           result_for) -> None:
        start = int(cfg.get("heartbeat_start", cfg["heartbeat_interval"]))
        interval = int(cfg["heartbeat_interval"])
        horizon = int(cfg["horizon"])
        for when in range(start, horizon + 1, interval):
            for node in nodes:
                result = result_for(node["id"], when)
                self.heartbeat(node["id"], when, result)

    def add_arrival_grid(self, shards: List[Dict[str, Any]], cfg: Dict[str, Any]) -> None:
        interval = int(cfg["arr_interval"])
        jitter = int(cfg.get("arr_jitter", 0))
        horizon = int(cfg["horizon"])
        for shard in shards:
            when = 0
            index = 0
            while when <= horizon:
                signal = 42.0 + 8.0 * (index % 17) + (self.rng.next_float() - 0.5) * 0.4
                self.arrival(shard["id"], when, index, signal)
                index += 1
                step = interval
                if jitter:
                    step += self.rng.next_int(-jitter, jitter)
                    if step < 1:
                        step = 1
                when += step

    def finalize_events(self) -> List[Dict[str, Any]]:
        indexed = list(enumerate(self.raw_events))
        indexed.sort(key=lambda pair: (pair[1]["time"], pair[1]["tie"], pair[0]))
        events: List[Dict[str, Any]] = []
        for seq, (_, raw) in enumerate(indexed, start=1):
            event = {"seq": seq}
            for key, value in raw.items():
                if key == "tie":
                    continue
                event[key] = value
            events.append(event)
        return events


def _node(node_id: str, name: str, site: str, priority: int,
          health: int, servable: int) -> Dict[str, Any]:
    return {
        "id": node_id,
        "name": name,
        "site": site,
        "priority": priority,
        "health_level": health,
        "servable_shards": servable,
    }


def _link(link_id: str, a: str, b: str, status: str = "up") -> Dict[str, Any]:
    return {"id": link_id, "a": a, "b": b, "status": status}


def _shard(sid: str, name: str, owner: str, deps: Optional[List[str]] = None) -> Dict[str, Any]:
    return {"id": sid, "name": name, "owner_node": owner, "dependencies": deps or []}


def _base_config(name: str, seed: int, **overrides: Any) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {
        "scenario": name,
        "seed": seed,
        "lease_duration": 30,
        "grace_period": 6,
        "heartbeat_interval": 3,
        "heartbeat_start": 3,
        "heartbeat_loss_threshold": 3,
        "renew_interval": 30,
        "renew_start": 30,
        "sync_interval": 5,
        "confirmation_max_age": 10,
        "min_health": 50,
        "arr_interval": 2,
        "arr_jitter": 0,
        "horizon": 120,
    }
    cfg.update(overrides)
    return cfg


def build_lease_critical(seed: int) -> Dict[str, Any]:
    """租约临界超时样本：续期恰在宽限边界，过期瞬间触发选举，优先级决胜。"""
    name = "lease_critical"
    cfg = _base_config(
        name, seed,
        lease_duration=10, grace_period=3,
        heartbeat_interval=2, heartbeat_start=1,
        heartbeat_loss_threshold=3,
        sync_interval=4, confirmation_max_age=100,
        min_health=50, arr_interval=1, arr_jitter=0, horizon=40,
    )
    nodes = [
        _node("N1", "主协调节点-铁塔站", "铁塔通量站", 100, 90, 2),
        _node("N2", "备用协调节点-谷地站", "谷地通量站", 80, 95, 4),
        _node("N3", "备用节点-山坡站", "山坡通量站", 70, 80, 2),
    ]
    links = [_link("L12", "N1", "N2"), _link("L13", "N1", "N3"), _link("L23", "N2", "N3")]
    shards = [
        _shard("S1_RAW", "三维风高频原始流", "N1", []),
        _shard("S2_FLUX", "湍流通量计算", "N2", ["S1_RAW"]),
    ]
    doc = {"station": "碳通量观测站-租约临界复核样本", "nodes": nodes,
           "links": links, "shards": shards, "initial_coordinator": "N1"}

    b = ScenarioBuilder(name, seed)
    for node in nodes:
        b.register(node["id"], 0)
    b.add_arrival_grid(shards, cfg)
    b.add_heartbeat_grid(nodes, cfg, lambda nid, t: "ok")
    # N1：t=7 时旧租约剩余恰为 grace=3（临期边界），续期成功；t=14 临期续期失败。
    b.renew("N1", 7, "ok")
    b.renew("N1", 14, "fail")
    # 候选节点保持租约有效（N2 最终在 t=17 选举时剩余 5 > grace 3）。
    for when in (12, 20, 28, 36):
        b.renew("N2", when, "ok")
    for when in (12, 22, 32):
        b.renew("N3", when, "ok")
    events = b.finalize_events()
    manifest = {
        "scenario": name, "seed": seed, "generator_version": GENERATOR_VERSION,
        "coverage": ["lease_critical_timeout", "near_expiry_boundary", "priority_election"],
        "expected": {
            "election_count": 1,
            "first_election_time": 17,
            "first_election_trigger": "lease_expiry",
            "elected": "N2",
            "decision_basis": "priority",
            "migration_order": ["S1_RAW", "S2_FLUX"],
            "loss_windows": 0,
            "duplicate_segments": 0,
        },
    }
    return {"nodes": doc, "config": cfg, "events": events, "manifest": manifest}


def build_multi_election(seed: int) -> Dict[str, Any]:
    """多节点同时竞选样本：优先级全平 → 健康等级决胜 → 可服务分片数决胜。"""
    name = "multi_election"
    cfg = _base_config(
        name, seed,
        lease_duration=12, grace_period=4,
        heartbeat_interval=2, heartbeat_start=2,
        sync_interval=4, confirmation_max_age=100,
        min_health=50, arr_interval=2, arr_jitter=0, horizon=36,
    )
    nodes = [
        _node("N1", "原协调者-主站", "铁塔通量站", 100, 90, 4),
        _node("N2", "竞选节点-谷地站", "谷地通量站", 90, 70, 2),
        _node("N3", "竞选节点-山坡站", "山坡通量站", 90, 90, 3),
        _node("N4", "竞选节点-河岸站", "河岸通量站", 90, 90, 5),
    ]
    links = [_link("L12", "N1", "N2"), _link("L13", "N1", "N3"),
             _link("L14", "N1", "N4"), _link("L23", "N2", "N3"),
             _link("L24", "N2", "N4"), _link("L34", "N3", "N4")]
    shards = [
        _shard("S1_RAW", "三维风高频原始流", "N1", []),
        _shard("S2_TURB", "湍流通量", "N2", ["S1_RAW"]),
        _shard("S3_CO2", "CO2 通量", "N3", ["S1_RAW"]),
        _shard("S4_CH4", "CH4 通量", "N4", ["S2_TURB", "S3_CO2"]),
    ]
    doc = {"station": "碳通量观测站-多节点竞选复核样本", "nodes": nodes,
           "links": links, "shards": shards, "initial_coordinator": "N1"}

    b = ScenarioBuilder(name, seed)
    for node in nodes:
        b.register(node["id"], 0)
    b.add_arrival_grid(shards, cfg)
    b.add_heartbeat_grid(nodes, cfg, lambda nid, t: "ok")
    b.renew("N1", 6, "ok")   # 租约 t=18 到期
    for nid in ("N2", "N3", "N4"):
        b.renew(nid, 10, "ok")   # t=18 时剩余 4，恰好临期但仍可竞选
        b.renew(nid, 20, "ok")
    b.renew("N4", 30, "ok")
    events = b.finalize_events()
    manifest = {
        "scenario": name, "seed": seed, "generator_version": GENERATOR_VERSION,
        "coverage": ["simultaneous_campaign", "priority_tie",
                      "health_tiebreak", "servable_shards_tiebreak"],
        "expected": {
            "election_count": 1,
            "first_election_time": 18,
            "first_election_trigger": "lease_expiry",
            "candidate_set": ["N2", "N3", "N4"],
            "elected": "N4",
            "decision_basis": "servable_shards",
            "round_criteria": ["priority", "health", "servable_shards"],
            "migration_order": ["S1_RAW", "S2_TURB", "S3_CO2", "S4_CH4"],
            "loss_windows": 0,
            "duplicate_segments": 0,
        },
    }
    return {"nodes": doc, "config": cfg, "events": events, "manifest": manifest}


def build_rejoin(seed: int) -> Dict[str, Any]:
    """故障节点恢复后重新加入并再次当选；含位点回退导致的重复同步段。"""
    name = "rejoin"
    cfg = _base_config(
        name, seed,
        lease_duration=20, grace_period=5,
        heartbeat_interval=3, heartbeat_start=3,
        heartbeat_loss_threshold=3,
        sync_interval=5, confirmation_max_age=10,
        min_health=50, arr_interval=2, arr_jitter=0, horizon=90,
    )
    nodes = [
        _node("N1", "主协调者-铁塔站", "铁塔通量站", 100, 95, 4),
        _node("N2", "副协调者-谷地站", "谷地通量站", 90, 80, 3),
        _node("N3", "中继节点-山坡站", "山坡通量站", 80, 95, 5),
    ]
    links = [_link("L12", "N1", "N2"), _link("L13", "N1", "N3"), _link("L23", "N2", "N3")]
    shards = [
        _shard("S1_RAW", "三维风高频原始流", "N1", []),
        _shard("S2_FLUX", "湍流通量计算", "N2", ["S1_RAW"]),
        _shard("S3_CO2", "CO2 通量", "N3", ["S2_FLUX"]),
    ]
    doc = {"station": "碳通量观测站-恢复重加入复核样本", "nodes": nodes,
           "links": links, "shards": shards, "initial_coordinator": "N1"}

    b = ScenarioBuilder(name, seed)
    for node in nodes:
        b.register(node["id"], 0)
    b.add_arrival_grid(shards, cfg)

    def hb_result(nid: str, when: int) -> str:
        if nid == "N1" and 12 <= when < 30:
            return "lost"
        if nid == "N2" and 42 <= when < 60:
            return "lost"
        return "ok"

    b.add_heartbeat_grid(nodes, cfg, hb_result)

    # 第一次中断：N1 故障并被隔离，t=18 连续 3 次心跳丢失触发选举 → N2。
    b.link("L12", 12, "down", "N1 网络中断")
    b.link("L13", 12, "down", "N1 网络中断")
    b.fault("N1", 12, "主协调者崩溃")
    # N1 在 t=30 恢复、链路恢复并重新注册加入集群。
    b.link("L12", 30, "up", "链路恢复")
    b.link("L13", 30, "up", "链路恢复")
    b.recover("N1", 30, "N1 硬件恢复")
    b.register("N1", 30)
    # 第二次中断：N2 故障隔离；其租约恰在 t=48 到期触发选举，重加入的 N1 凭优先级再次当选。
    b.link("L12", 42, "down", "N2 网络中断")
    b.link("L23", 42, "down", "N2 网络中断")
    b.fault("N2", 42, "副协调者崩溃")
    b.link("L12", 60, "up", "链路恢复")
    b.link("L23", 60, "up", "链路恢复")
    b.recover("N2", 60, "N2 硬件恢复")
    b.register("N2", 60)

    # 租约续期脚本（与故障窗口对齐；续期时刻严格早于其所延展租约的到期点，
    # 避免“到期时刻与续期事件同一逻辑时刻”造成的边界级联）。
    # N1 首任租约：t=0 注册 exp20，t=10 续期 -> exp30（E1@18 仍有效）。
    b.renew("N1", 10, "ok")
    # N1 t=30 重新注册 -> exp50；t=47 续期 -> exp67（E2@48 有效）。
    b.renew("N1", 47, "ok")
    # E2 后 N1 任协调者：t=60 续期 -> exp80；t=78 续期 -> exp98（覆盖 horizon=90）。
    b.renew("N1", 60, "ok")
    b.renew("N1", 78, "ok")
    # N2：t=10 续期 -> exp30；t=28 续期 -> exp48，恰在 t=48 到期触发 E2。
    b.renew("N2", 10, "ok")
    b.renew("N2", 28, "ok")
    # N2 故障窗口内的续期失败（其租约已在 E2@48 触发并移交）。
    b.renew("N2", 50, "fail")
    # N3 候选租约：t=29 续期 -> exp49（E2@48 剩余 1，临期但合格）。
    b.renew("N3", 10, "ok")
    b.renew("N3", 29, "ok")
    b.renew("N3", 50, "ok")
    b.renew("N3", 70, "ok")

    events = b.finalize_events()
    manifest = {
        "scenario": name, "seed": seed, "generator_version": GENERATOR_VERSION,
        "coverage": ["heartbeat_loss_election", "lease_critical_election",
                     "fault_node_recover_rejoin", "rejoined_node_elected",
                     "checkpoint_rollback_duplicate"],
        "expected": {
            "election_count": 2,
            "elections": [
                {"time": 18, "trigger": "heartbeat_loss", "elected": "N2"},
                {"time": 48, "trigger": "lease_expiry", "elected": "N1"},
            ],
            "rejoin_node": "N1",
            "migration_orders": [["S1_RAW", "S2_FLUX", "S3_CO2"],
                                 ["S1_RAW", "S2_FLUX", "S3_CO2"]],
            "duplicate_segments_min": 2,
            "loss_windows": 0,
        },
    }
    return {"nodes": doc, "config": cfg, "events": events, "manifest": manifest}


def build_main(seed: int) -> Dict[str, Any]:
    """主样本：固定种子的完整故障转移故事。

    N1(主) 在 t=42 中断 → t=48 心跳阈值选举 N2；故障窗口内未确认位点的
    分片按 head 续接产生丢失窗口。N2 在 t=66 中断 → t=72 选举 N3，
    再次产生丢失窗口。N1/N2 先后恢复重加入，t=135 N3 租约续期触发
    第三次选举，恢复后的 N1 凭最高优先级重新接管。
    """
    name = "main"
    cfg = _base_config(
        name, seed,
        lease_duration=60, grace_period=8,
        heartbeat_interval=3, heartbeat_start=3,
        heartbeat_loss_threshold=3,
        sync_interval=5, confirmation_max_age=8,
        min_health=50, arr_interval=2, arr_jitter=0, horizon=150,
    )
    nodes = [
        _node("N1", "主协调节点-铁塔主站", "铁塔通量站", 100, 95, 4),
        _node("N2", "副协调节点-谷地站", "谷地通量站", 90, 85, 4),
        _node("N3", "中继协调节点-山坡站", "山坡通量站", 80, 90, 3),
        _node("N4", "备份节点-河岸站", "河岸通量站", 70, 95, 5),
    ]
    links = [_link("L12", "N1", "N2"), _link("L13", "N1", "N3"),
             _link("L14", "N1", "N4"), _link("L23", "N2", "N3"),
             _link("L24", "N2", "N4"), _link("L34", "N3", "N4")]
    shards = [
        _shard("S1_RAW", "三维风高频原始流", "N1", []),
        _shard("S2_TURB", "湍流通量计算", "N2", ["S1_RAW"]),
        _shard("S3_CO2", "CO2 通量同步", "N3", ["S2_TURB"]),
        _shard("S4_CH4", "CH4 通量同步", "N4", ["S1_RAW"]),
    ]
    doc = {"station": "碳通量观测站-多点位高频同步主推演样本", "nodes": nodes,
           "links": links, "shards": shards, "initial_coordinator": "N1"}

    b = ScenarioBuilder(name, seed)
    for node in nodes:
        b.register(node["id"], 0)
    b.add_arrival_grid(shards, cfg)

    def hb_result(nid: str, when: int) -> str:
        if nid == "N1" and 42 <= when < 100:
            return "lost"
        if nid == "N2" and 66 <= when < 120:
            return "lost"
        return "ok"

    b.add_heartbeat_grid(nodes, cfg, hb_result)

    # 第一次网络中断：N1 被完全隔离并故障。
    for lid in ("L12", "L13", "L14"):
        b.link(lid, 42, "down", "主站网络中断")
    b.fault("N1", 42, "主协调节点失联/崩溃")
    # N2 段故障隔离。
    b.link("L23", 66, "down", "谷地站网络中断")
    b.link("L24", 66, "down", "谷地站网络中断")
    b.fault("N2", 66, "副协调节点失联/崩溃")
    # N1 恢复并重新加入。
    for lid in ("L12", "L13", "L14"):
        b.link(lid, 100, "up", "主站链路恢复")
    b.recover("N1", 100, "N1 恢复")
    b.register("N1", 100)
    # N2 恢复并重新加入。
    b.link("L23", 120, "up", "谷地站链路恢复")
    b.link("L24", 120, "up", "谷地站链路恢复")
    b.recover("N2", 120, "N2 恢复")
    b.register("N2", 120)

    # 租约续期编排。
    for nid in ("N1", "N2", "N3", "N4"):
        b.renew(nid, 30, "ok")
    b.renew("N1", 90, "fail")
    b.renew("N1", 140, "ok")
    b.renew("N2", 60, "ok")
    b.renew("N2", 90, "fail")
    b.renew("N2", 150, "ok")
    b.renew("N3", 75, "ok")
    b.renew("N3", 135, "ok")
    b.renew("N4", 90, "ok")
    b.renew("N4", 150, "ok")

    events = b.finalize_events()
    manifest = {
        "scenario": name, "seed": seed, "generator_version": GENERATOR_VERSION,
        "coverage": ["seeded_full_incident", "heartbeat_loss_election",
                     "lease_expiry_election", "task_migration_dag_order",
                     "data_loss_window", "fault_node_recover_rejoin",
                     "rejoined_node_elected"],
        "expected": {
            "election_count": 3,
            "elections": [
                {"time": 48, "trigger": "heartbeat_loss", "elected": "N2"},
                {"time": 72, "trigger": "heartbeat_loss", "elected": "N3"},
                {"time": 135, "trigger": "lease_expiry", "elected": "N1"},
            ],
            "loss_windows_min": 3,
        },
    }
    return {"nodes": doc, "config": cfg, "events": events, "manifest": manifest}


def build_no_coordinator(seed: int) -> Dict[str, Any]:
    """无协调者样本：原协调者故障，其余节点健康等级均低于最低门槛。"""
    name = "no_coordinator"
    cfg = _base_config(
        name, seed,
        lease_duration=20, grace_period=4,
        heartbeat_interval=3, heartbeat_start=3,
        heartbeat_loss_threshold=3,
        sync_interval=4, confirmation_max_age=10,
        min_health=80, arr_interval=2, arr_jitter=0, horizon=60,
    )
    nodes = [
        _node("N1", "原协调者-主站", "铁塔通量站", 100, 90, 3),
        _node("N2", "低健康备用-谷地站", "谷地通量站", 80, 60, 3),
        _node("N3", "低健康备用-山坡站", "山坡通量站", 70, 70, 2),
    ]
    links = [_link("L12", "N1", "N2"), _link("L13", "N1", "N3"), _link("L23", "N2", "N3")]
    shards = [
        _shard("S1_RAW", "三维风高频原始流", "N1", []),
        _shard("S2_FLUX", "湍流通量计算", "N2", ["S1_RAW"]),
    ]
    doc = {"station": "碳通量观测站-无协调者复核样本", "nodes": nodes,
           "links": links, "shards": shards, "initial_coordinator": "N1"}

    b = ScenarioBuilder(name, seed)
    for node in nodes:
        b.register(node["id"], 0)
    b.add_arrival_grid(shards, cfg)
    b.add_heartbeat_grid(
        nodes, cfg,
        lambda nid, t: "lost" if (nid == "N1" and 6 <= t < 30) else "ok")
    b.link("L12", 6, "down", "主站中断")
    b.link("L13", 6, "down", "主站中断")
    b.fault("N1", 6, "原协调者故障")
    b.link("L12", 30, "up", "链路恢复")
    b.link("L13", 30, "up", "链路恢复")
    b.recover("N1", 30, "N1 恢复")
    b.register("N1", 30)
    b.renew("N1", 10, "ok")
    b.renew("N2", 10, "ok")
    b.renew("N3", 10, "ok")
    events = b.finalize_events()
    manifest = {
        "scenario": name, "seed": seed, "generator_version": GENERATOR_VERSION,
        "coverage": ["no_coordinator_health_threshold", "sync_halt_loss"],
        "expected": {
            "election_count": 1,
            "elected": None,
            "no_coordinator": True,
            "loss_windows_min": 1,
        },
    }
    return {"nodes": doc, "config": cfg, "events": events, "manifest": manifest}


PRESET_BUILDERS = {
    "lease_critical": build_lease_critical,
    "multi_election": build_multi_election,
    "rejoin": build_rejoin,
    "main": build_main,
    "no_coordinator": build_no_coordinator,
}


def build_scenario(name: str, seed: Optional[int] = None) -> Dict[str, Any]:
    if name not in PRESET_BUILDERS:
        raise KeyError("未知场景预设：%s（可选：%s）" % (name, ", ".join(PRESET_BUILDERS)))
    return PRESET_BUILDERS[name](DEFAULT_SEED if seed is None else seed)


def write_scenario(out_root: str, name: str, seed: Optional[int] = None) -> str:
    bundle = build_scenario(name, seed)
    target = os.path.join(out_root, name)
    os.makedirs(target, exist_ok=True)
    with open(os.path.join(target, "nodes.json"), "w", encoding="utf-8") as handle:
        json.dump(bundle["nodes"], handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    with open(os.path.join(target, "lease_config.json"), "w", encoding="utf-8") as handle:
        json.dump(bundle["config"], handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    with open(os.path.join(target, "events.json"), "w", encoding="utf-8") as handle:
        json.dump({"scenario": name, "seed": bundle["manifest"]["seed"],
                   "generator": "carbon_sync.generator",
                   "generator_version": GENERATOR_VERSION,
                   "event_count": len(bundle["events"]),
                   "events": bundle["events"]},
                  handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with open(os.path.join(target, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(bundle["manifest"], handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return target


def generate_all(out_root: str, seed: int = DEFAULT_SEED,
                 names: Optional[List[str]] = None) -> List[str]:
    names = names or list(PRESET_BUILDERS.keys())
    paths = [write_scenario(out_root, name, seed) for name in names]
    index = {
        "generator": "carbon_sync.generator",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "scenarios": names,
        "note": "所有样本由固定种子确定性生成；重新运行 generate 将得到字节一致的文件。",
    }
    with open(os.path.join(out_root, "generator_index.json"), "w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return paths
