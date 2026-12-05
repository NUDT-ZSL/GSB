"""输入加载、结构化校验与节点—链路状态模型构建。

校验失败时返回汇总的结构化错误清单（conflict_type + 涉及标识 ids），
由调用方终止推演并落盘错误清单。本模块不读取系统时钟。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple


# 冲突类型常量（同时作为结构化错误的 conflict_type）
DUP_NODE_ID = "duplicate_node_id"
MISSING_NODE_FIELD = "missing_node_field"
INVALID_NODE_FIELD = "invalid_node_field"
DUP_LINK_ID = "duplicate_link_id"
LINK_ENDPOINT_MISSING = "link_endpoint_not_found"
INVALID_LINK_STATUS = "invalid_link_status"
DUP_SHARD_ID = "duplicate_shard_id"
SHARD_OWNER_MISSING = "shard_owner_not_found"
DEPENDENCY_MISSING = "dependency_shard_not_found"
DEPENDENCY_SELF_LOOP = "dependency_self_loop"
DEPENDENCY_CYCLE = "dependency_cycle"
INVALID_LEASE_DURATION = "invalid_lease_duration"
INVALID_GRACE_PERIOD = "invalid_grace_period"
GRACE_EXCEEDS_LEASE = "grace_period_exceeds_lease_duration"
INVALID_CONFIG_VALUE = "invalid_config_value"
INITIAL_COORDINATOR_MISSING = "initial_coordinator_not_found"
EVENT_SEQ_DUPLICATE = "duplicate_event_seq"
EVENT_TIME_INVALID = "invalid_event_time"
EVENT_TYPE_UNKNOWN = "unknown_event_type"
EVENT_NODE_MISSING = "event_node_not_found"
EVENT_SHARD_MISSING = "event_shard_not_found"

KNOWN_EVENT_TYPES = {
    "node_register",
    "lease_renew",
    "heartbeat",
    "node_fault",
    "node_recover",
    "link_status",
    "data_arrival",
}

REQUIRED_NODE_FIELDS = ("id", "priority", "health_level", "servable_shards")


def make_error(code: str, conflict_type: str, message: str,
               ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """构造一条结构化错误。"""
    return {
        "code": code,
        "conflict_type": conflict_type,
        "message": message,
        "ids": list(ids or []),
    }


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_scenario_inputs(input_dir: str) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """加载一个推演样本目录下的三份输入。"""
    nodes_doc = load_json(os.path.join(input_dir, "nodes.json"))
    config_doc = load_json(os.path.join(input_dir, "lease_config.json"))
    events_path = os.path.join(input_dir, "events.json")
    events_doc = load_json(events_path) if os.path.exists(events_path) else {"events": []}
    events = events_doc.get("events", []) if isinstance(events_doc, dict) else events_doc
    return nodes_doc, config_doc, events


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_nonneg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_config(config: Any) -> List[Dict[str, Any]]:
    """校验租约配置与推演参数。"""
    errors: List[Dict[str, Any]] = []
    if not isinstance(config, dict):
        return [make_error("CONFIG_NOT_OBJECT", "invalid_config",
                           "租约配置必须是 JSON 对象", ["lease_config.json"])]

    duration = config.get("lease_duration")
    grace = config.get("grace_period")
    if not _is_positive_int(duration):
        errors.append(make_error(
            "LEASE_DURATION_INVALID", INVALID_LEASE_DURATION,
            "lease_duration 必须为正整数",
            ["lease_duration=%r" % (duration,)]))
    if not _is_positive_int(grace):
        errors.append(make_error(
            "GRACE_PERIOD_INVALID", INVALID_GRACE_PERIOD,
            "grace_period 必须为正整数",
            ["grace_period=%r" % (grace,)]))
    if _is_positive_int(duration) and _is_positive_int(grace) and grace > duration:
        errors.append(make_error(
            "GRACE_EXCEEDS_LEASE", GRACE_EXCEEDS_LEASE,
            "宽限期 grace_period=%d 不得超过租约时长 lease_duration=%d" % (grace, duration),
            ["grace_period", "lease_duration"]))

    positive_fields = (
        "heartbeat_interval",
        "heartbeat_loss_threshold",
        "renew_interval",
        "sync_interval",
        "confirmation_max_age",
        "horizon",
    )
    for field in positive_fields:
        if field in config and not _is_positive_int(config[field]):
            errors.append(make_error(
                "CONFIG_VALUE_INVALID_%s" % field.upper(), INVALID_CONFIG_VALUE,
                "配置字段 %s 必须为正整数，实际为 %r" % (field, config[field]),
                [field]))

    min_health = config.get("min_health", 0)
    if not (_is_nonneg_int(min_health) and min_health <= 100):
        errors.append(make_error(
            "MIN_HEALTH_INVALID", INVALID_CONFIG_VALUE,
            "min_health 必须是 0..100 的整数，实际为 %r" % (min_health,),
            ["min_health"]))

    seed = config.get("seed")
    if seed is not None and not isinstance(seed, int) or isinstance(seed, bool):
        if seed is not None:
            errors.append(make_error(
                "SEED_INVALID", INVALID_CONFIG_VALUE,
                "seed 必须为整数，实际为 %r" % (seed,), ["seed"]))
    return errors


def topo_order(shards: List[Dict[str, Any]]) -> Tuple[Optional[List[str]], List[Dict[str, Any]]]:
    """对分片依赖图做确定性 Kahn 拓扑排序（就绪集合按分片标识升序）。

    返回 (顺序, 错误列表)；存在环时顺序为 None。
    """
    errors: List[Dict[str, Any]] = []
    ids = [s["id"] for s in shards]
    id_set = set(ids)
    deps: Dict[str, List[str]] = {sid: [] for sid in ids}
    indegree: Dict[str, int] = {sid: 0 for sid in ids}
    for shard in shards:
        sid = shard["id"]
        for dep in shard.get("dependencies", []) or []:
            if dep not in id_set:
                errors.append(make_error(
                    "DEPENDENCY_NOT_FOUND", DEPENDENCY_MISSING,
                    "分片 %s 的依赖分片 %s 不在分片清单中" % (sid, dep),
                    [sid, dep]))
                continue
            if dep == sid:
                errors.append(make_error(
                    "DEPENDENCY_SELF_LOOP", DEPENDENCY_SELF_LOOP,
                    "分片 %s 依赖自身，构成自环" % sid, [sid]))
                continue
            if dep not in deps[sid]:
                deps[sid].append(dep)
                indegree[sid] += 1
    if errors:
        return None, errors

    # 依赖方向：shard 依赖 dep；迁移/排序时 dep 必须先行。
    # 构建 dep -> 被依赖者列表
    children: Dict[str, List[str]] = {sid: [] for sid in ids}
    for sid, dep_list in deps.items():
        for dep in dep_list:
            children[dep].append(sid)

    ready = sorted([sid for sid in ids if indegree[sid] == 0])
    order: List[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for child in sorted(children[current]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
        ready.sort()
    if len(order) != len(ids):
        cycle_nodes = sorted([sid for sid in ids if indegree[sid] > 0])
        errors.append(make_error(
            "DEPENDENCY_CYCLE", DEPENDENCY_CYCLE,
            "分片依赖图存在环，环上涉及分片：%s" % ", ".join(cycle_nodes),
            cycle_nodes))
        return None, errors
    return order, []


def validate_model(nodes_doc: Any, config: Dict[str, Any],
                   events: Optional[List[Dict[str, Any]]] = None
                   ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """校验节点清单 + 租约配置 + （可选）事件流，构建模型。

    返回 (错误清单, 模型)。错误清单非空时模型为 None。
    """
    errors: List[Dict[str, Any]] = []

    if not isinstance(nodes_doc, dict):
        errors.append(make_error("NODES_NOT_OBJECT", "invalid_node_inventory",
                                 "观测节点清单必须是 JSON 对象", ["nodes.json"]))
        errors.extend(validate_config(config))
        return errors, None

    errors.extend(validate_config(config))

    nodes = nodes_doc.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        errors.append(make_error("NODES_EMPTY", "node_inventory_empty",
                                 "观测节点清单 nodes 必须是非空数组", ["nodes"]))
        nodes = []

    node_by_id: Dict[str, Dict[str, Any]] = {}
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(make_error("NODE_NOT_OBJECT", INVALID_NODE_FIELD,
                                     "第 %d 个节点不是对象" % index, ["nodes[%d]" % index]))
            continue
        nid = node.get("id")
        if not isinstance(nid, str) or not nid:
            errors.append(make_error("NODE_ID_MISSING", MISSING_NODE_FIELD,
                                     "第 %d 个节点缺少非空字符串 id" % index,
                                     ["nodes[%d].id" % index]))
            continue
        if nid in node_by_id:
            errors.append(make_error("DUPLICATE_NODE_ID", DUP_NODE_ID,
                                     "节点标识重复：%s" % nid, [nid]))
            continue
        for field in REQUIRED_NODE_FIELDS:
            if field == "id":
                continue
            if field not in node:
                errors.append(make_error(
                    "NODE_FIELD_MISSING_%s" % field.upper(), MISSING_NODE_FIELD,
                    "节点 %s 缺少字段 %s" % (nid, field), [nid, field]))
            elif field == "health_level":
                value = node[field]
                if not (_is_nonneg_int(value) and value <= 100):
                    errors.append(make_error(
                        "NODE_HEALTH_INVALID", INVALID_NODE_FIELD,
                        "节点 %s 的 health_level 必须是 0..100 整数" % nid,
                        [nid, "health_level"]))
            elif field in ("priority", "servable_shards"):
                if not _is_nonneg_int(node[field]):
                    errors.append(make_error(
                        "NODE_FIELD_INVALID_%s" % field.upper(), INVALID_NODE_FIELD,
                        "节点 %s 的 %s 必须是非负整数" % (nid, field),
                        [nid, field]))
        node_by_id[nid] = node

    # 链路状态模型
    links = nodes_doc.get("links", []) or []
    link_by_id: Dict[str, Dict[str, Any]] = {}
    if not isinstance(links, list):
        errors.append(make_error("LINKS_NOT_LIST", "invalid_link_model",
                                 "links 必须是数组", ["links"]))
        links = []
    for link in links:
        if not isinstance(link, dict):
            errors.append(make_error("LINK_NOT_OBJECT", "invalid_link_model",
                                     "链路条目必须是对象", ["links"]))
            continue
        lid = link.get("id")
        if not isinstance(lid, str) or not lid:
            errors.append(make_error("LINK_ID_MISSING", "missing_link_field",
                                     "链路缺少非空 id", ["links.id"]))
            continue
        if lid in link_by_id:
            errors.append(make_error("DUPLICATE_LINK_ID", DUP_LINK_ID,
                                     "链路标识重复：%s" % lid, [lid]))
            continue
        endpoints = [link.get("a"), link.get("b")]
        for endpoint in endpoints:
            if endpoint not in node_by_id:
                errors.append(make_error(
                    "LINK_ENDPOINT_MISSING", LINK_ENDPOINT_MISSING,
                    "链路 %s 的端点 %r 不在节点清单中" % (lid, endpoint),
                    [lid, str(endpoint)]))
        status = link.get("status", "up")
        if status not in ("up", "down"):
            errors.append(make_error("LINK_STATUS_INVALID", INVALID_LINK_STATUS,
                                     "链路 %s 的 status 必须是 up/down，实际为 %r" % (lid, status),
                                     [lid, "status"]))
        link_by_id[lid] = link

    # 分片与依赖 DAG
    shards = nodes_doc.get("shards", []) or []
    shard_by_id: Dict[str, Dict[str, Any]] = {}
    if not isinstance(shards, list) or not shards:
        errors.append(make_error("SHARDS_EMPTY", "shard_inventory_empty",
                                 "观测分片 shards 必须是非空数组", ["shards"]))
        shards = []
    for shard in shards:
        if not isinstance(shard, dict):
            errors.append(make_error("SHARD_NOT_OBJECT", "invalid_shard_model",
                                     "分片条目必须是对象", ["shards"]))
            continue
        sid = shard.get("id")
        if not isinstance(sid, str) or not sid:
            errors.append(make_error("SHARD_ID_MISSING", "missing_shard_field",
                                     "分片缺少非空 id", ["shards.id"]))
            continue
        if sid in shard_by_id:
            errors.append(make_error("DUPLICATE_SHARD_ID", DUP_SHARD_ID,
                                     "分片标识重复：%s" % sid, [sid]))
            continue
        owner = shard.get("owner_node")
        if owner not in node_by_id:
            errors.append(make_error(
                "SHARD_OWNER_MISSING", SHARD_OWNER_MISSING,
                "分片 %s 的归属节点 %r 不在观测节点清单中" % (sid, owner),
                [sid, str(owner)]))
        shard_by_id[sid] = shard

    topo_order_list, topo_errors = topo_order(shards)
    errors.extend(topo_errors)

    initial = nodes_doc.get("initial_coordinator")
    if initial is not None and initial not in node_by_id:
        errors.append(make_error(
            "INITIAL_COORDINATOR_MISSING", INITIAL_COORDINATOR_MISSING,
            "初始协调者 %r 不在节点清单中" % initial, [str(initial)]))
    if initial is None and node_by_id:
        initial = sorted(node_by_id.keys())[0]

    if events is not None:
        errors.extend(validate_events(events, node_by_id, shard_by_id))

    if errors:
        return errors, None

    model = {
        "station": nodes_doc.get("station", "未命名碳通量观测站"),
        "nodes": [node_by_id[nid] for nid in node_by_id],
        "node_by_id": node_by_id,
        "links": [link_by_id[lid] for lid in link_by_id],
        "link_by_id": link_by_id,
        "shards": [shard_by_id[sid] for sid in shard_by_id],
        "shard_by_id": shard_by_id,
        "topo_order": topo_order_list or [],
        "initial_coordinator": initial,
    }
    return errors, model


def validate_events(events: List[Dict[str, Any]],
                    node_by_id: Dict[str, Dict[str, Any]],
                    shard_by_id: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """对事件流做轻量结构校验（序号唯一、时刻非负、类型已知、引用存在）。"""
    errors: List[Dict[str, Any]] = []
    seen_seq: Dict[Any, int] = {}
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(make_error("EVENT_NOT_OBJECT", "invalid_event",
                                      "第 %d 条事件不是对象" % index, ["events[%d]" % index]))
            continue
        seq = event.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            errors.append(make_error("EVENT_SEQ_INVALID", "invalid_event_seq",
                                     "事件 seq 必须为整数（events[%d]）" % index,
                                     ["events[%d].seq" % index]))
        elif seq in seen_seq:
            errors.append(make_error("EVENT_SEQ_DUPLICATE", EVENT_SEQ_DUPLICATE,
                                     "事件序号重复：seq=%s（events[%d] 与 events[%d]）"
                                     % (seq, seen_seq[seq], index), [str(seq)]))
        else:
            seen_seq[seq] = index
        when = event.get("time")
        if not _is_nonneg_int(when):
            errors.append(make_error("EVENT_TIME_INVALID", EVENT_TIME_INVALID,
                                     "事件 seq=%r 的 time 必须是非负整数" % seq,
                                     ["seq=%r" % seq]))
        etype = event.get("type")
        if etype not in KNOWN_EVENT_TYPES:
            errors.append(make_error("EVENT_TYPE_UNKNOWN", EVENT_TYPE_UNKNOWN,
                                     "事件 seq=%r 类型未知：%r" % (seq, etype),
                                     ["seq=%r" % seq, str(etype)]))
            continue
        if etype in ("node_register", "lease_renew", "heartbeat",
                     "node_fault", "node_recover"):
            nid = event.get("node")
            if nid not in node_by_id:
                errors.append(make_error("EVENT_NODE_MISSING", EVENT_NODE_MISSING,
                                          "事件 seq=%s 引用节点 %r 不存在" % (seq, nid),
                                          ["seq=%s" % seq, str(nid)]))
        if etype == "link_status":
            lid = event.get("link")
            # 链路可能在清单中；引用校验交给引擎按 link_by_id 处理，这里不重复报错
            if not isinstance(lid, str):
                errors.append(make_error("EVENT_LINK_INVALID", "invalid_event_link",
                                          "link_status 事件 seq=%s 缺少 link" % seq,
                                          ["seq=%s" % seq]))
        if etype == "data_arrival":
            sid = event.get("shard")
            if sid not in shard_by_id:
                errors.append(make_error("EVENT_SHARD_MISSING", EVENT_SHARD_MISSING,
                                          "到达事件 seq=%s 引用分片 %r 不存在" % (seq, sid),
                                          ["seq=%s" % seq, str(sid)]))
            if not isinstance(event.get("point_index"), int) or isinstance(event.get("point_index"), bool):
                errors.append(make_error("EVENT_POINT_INVALID", "invalid_data_point",
                                          "到达事件 seq=%s 的 point_index 必须为整数" % seq,
                                          ["seq=%s" % seq]))
        if etype == "heartbeat" and event.get("result") not in ("ok", "lost"):
            errors.append(make_error("HEARTBEAT_RESULT_INVALID", "invalid_heartbeat_result",
                                      "心跳事件 seq=%s 的 result 必须是 ok/lost" % seq,
                                      ["seq=%s" % seq]))
        if etype == "lease_renew" and event.get("result") not in ("ok", "fail"):
            errors.append(make_error("RENEW_RESULT_INVALID", "invalid_renew_result",
                                     "续期事件 seq=%s 的 result 必须是 ok/fail" % seq,
                                     ["seq=%s" % seq]))
        if etype == "link_status" and event.get("status") not in ("up", "down"):
            errors.append(make_error("LINK_EVENT_STATUS_INVALID", INVALID_LINK_STATUS,
                                     "链路事件 seq=%s 的 status 必须是 up/down" % seq,
                                     ["seq=%s" % seq]))
    return errors
