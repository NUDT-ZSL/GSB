"""样本与策略声明的加载及合法性校验。

样本目录需包含：
  incidents.json  接警流水
  topology.json   链路段依赖拓扑与各段容量参考值
  health.json     各链路段逐逻辑时刻整型健康采样
策略声明为独立 JSON 文件（时效上限、窗口、阈值、降级系数、分流比例、调整声明）。
"""

import json
import os

from .errors import SimError

TIMESTAMP_FIELDS = [
    "t_receive",
    "t_intake_done",
    "t_dispatch_sent",
    "t_station_recv",
    "t_feedback_est",
]

# 分段 -> (起始时刻字段, 结束时刻字段)，顺序即依赖拓扑中距受理台由近及远
SEGMENT_BOUNDS = {
    "intake": ("t_receive", "t_intake_done"),
    "dispatch": ("t_intake_done", "t_dispatch_sent"),
    "station_recv": ("t_dispatch_sent", "t_station_recv"),
    "feedback": ("t_station_recv", "t_feedback_est"),
}
SEGMENTS = list(SEGMENT_BOUNDS.keys())

LINKS = [
    "intake_console",
    "dispatch_server",
    "radio_trunk",
    "vehicle_terminal",
    "video_channel",
]

REQUIRED_POLICY_FIELDS = [
    "time_limits",
    "health_threshold",
    "health_window",
    "degrade_factor",
    "divert_ratio",
    "capacity",
    "trigger",
]


def _load_json(path, code):
    if not os.path.isfile(path):
        raise SimError("E_SAMPLE_MISSING", "样本文件不存在: %s" % path, {"path": path})
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise SimError(
            "E_JSON_PARSE",
            "JSON 解析失败: %s (%s)" % (path, exc),
            {"path": path, "error": str(exc)},
        )


def _require(cond, code, message, details=None):
    if not cond:
        raise SimError(code, message, details)


def load_incidents(path):
    data = _load_json(path, "E_SAMPLE_MISSING")
    _require(
        isinstance(data, dict) and isinstance(data.get("incidents"), list),
        "E_SCHEMA",
        "incidents.json 须为对象且含 incidents 数组",
    )
    seen = set()
    flows = []
    for idx, raw in enumerate(data["incidents"]):
        _require(isinstance(raw, dict), "E_SCHEMA", "警情记录须为对象", {"index": idx})
        inc_id = raw.get("id")
        _require(
            isinstance(inc_id, str) and inc_id,
            "E_SCHEMA",
            "警情编号缺失或非字符串",
            {"index": idx},
        )
        _require(
            inc_id not in seen,
            "E_DUP_ID",
            "警情编号重复: %s" % inc_id,
            {"incident_id": inc_id},
        )
        seen.add(inc_id)
        _require(
            isinstance(raw.get("level"), str) and raw["level"],
            "E_SCHEMA",
            "警情等级缺失",
            {"incident_id": inc_id},
        )
        _require(
            isinstance(raw.get("district"), str) and raw["district"],
            "E_SCHEMA",
            "辖区缺失",
            {"incident_id": inc_id},
        )
        times = {}
        for field in TIMESTAMP_FIELDS:
            value = raw.get(field)
            if value is None:
                times[field] = None
                continue
            _require(
                isinstance(value, int) and not isinstance(value, bool),
                "E_SCHEMA",
                "时刻字段须为整数或空: %s" % field,
                {"incident_id": inc_id, "field": field, "value": value},
            )
            _require(
                value >= 0,
                "E_NEG_TIME",
                "时刻字段为负: %s=%d" % (field, value),
                {"incident_id": inc_id, "field": field, "value": value},
            )
            times[field] = value
        flows.append(
            {
                "id": inc_id,
                "level": raw["level"],
                "district": raw["district"],
                "times": times,
            }
        )
    return flows


def load_topology(path):
    data = _load_json(path, "E_SAMPLE_MISSING")
    _require(
        isinstance(data, dict)
        and data.get("links") == LINKS
        and isinstance(data.get("segments"), dict),
        "E_TOPOLOGY",
        "topology.json 须声明 links=%s 及 segments 映射" % LINKS,
    )
    segments = data["segments"]
    _require(
        sorted(segments.keys()) == sorted(SEGMENTS),
        "E_TOPOLOGY",
        "拓扑分段须覆盖 %s" % SEGMENTS,
        {"found": sorted(segments.keys())},
    )
    for seg in SEGMENTS:
        spec = segments[seg]
        links = spec.get("links")
        cap_ref = spec.get("capacity_ref")
        _require(
            isinstance(links, list) and links and all(l in LINKS for l in links),
            "E_TOPOLOGY",
            "分段 %s 的 links 非法" % seg,
            {"segment": seg, "links": links},
        )
        _require(
            isinstance(cap_ref, int) and cap_ref > 0,
            "E_TOPOLOGY",
            "分段 %s 的 capacity_ref 须为正整数" % seg,
            {"segment": seg},
        )
    return {"links": list(LINKS), "segments": {s: segments[s] for s in SEGMENTS}}


def load_health(path):
    data = _load_json(path, "E_SAMPLE_MISSING")
    _require(
        isinstance(data, dict)
        and isinstance(data.get("period"), int)
        and data["period"] > 0
        and isinstance(data.get("samples"), dict),
        "E_HEALTH",
        "health.json 须含正整数 period 与 samples 映射",
    )
    samples = data["samples"]
    _require(
        sorted(samples.keys()) == sorted(LINKS),
        "E_HEALTH",
        "健康采样须覆盖全部链路段 %s" % LINKS,
        {"found": sorted(samples.keys())},
    )
    length = None
    for link in LINKS:
        series = samples[link]
        _require(
            isinstance(series, list) and series,
            "E_HEALTH",
            "链路段 %s 健康采样为空" % link,
        )
        for i, v in enumerate(series):
            _require(
                isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100,
                "E_HEALTH",
                "链路段 %s 第 %d 个健康采样须为 0..100 整数" % (link, i),
                {"link": link, "index": i, "value": v},
            )
        if length is None:
            length = len(series)
        _require(
            len(series) == length,
            "E_HEALTH",
            "各链路段健康采样长度不一致",
        )
    return {"period": data["period"], "steps": length, "samples": samples}


def load_policy(path):
    data = _load_json(path, "E_POLICY_MISSING")
    _require(isinstance(data, dict), "E_POLICY_FIELD", "策略文件须为 JSON 对象")
    for field in REQUIRED_POLICY_FIELDS:
        _require(
            field in data,
            "E_POLICY_FIELD",
            "策略文件缺少必填字段: %s" % field,
            {"missing_field": field},
        )
    limits = data["time_limits"]
    _require(
        isinstance(limits, dict)
        and limits
        and all(isinstance(v, int) and v > 0 for v in limits.values()),
        "E_POLICY_FIELD",
        "time_limits 须为 等级->正整数秒 的映射",
    )
    _require(
        isinstance(data["health_threshold"], int)
        and 0 <= data["health_threshold"] <= 100,
        "E_POLICY_FIELD",
        "health_threshold 须为 0..100 整数",
    )
    _require(
        isinstance(data["health_window"], int) and data["health_window"] >= 1,
        "E_POLICY_FIELD",
        "health_window 须为正整数",
    )
    _require(
        isinstance(data["degrade_factor"], (int, float))
        and not isinstance(data["degrade_factor"], bool)
        and data["degrade_factor"] >= 1,
        "E_POLICY_FIELD",
        "degrade_factor 须为 >=1 的数值",
    )
    _require(
        isinstance(data["divert_ratio"], (int, float))
        and not isinstance(data["divert_ratio"], bool)
        and 0 <= data["divert_ratio"] <= 1,
        "E_POLICY_FIELD",
        "divert_ratio 须为 0..1 的数值",
    )
    capacity = data["capacity"]
    _require(
        isinstance(capacity, dict)
        and sorted(capacity.keys()) == sorted(SEGMENTS)
        and all(isinstance(v, int) and v > 0 for v in capacity.values()),
        "E_POLICY_FIELD",
        "capacity 须覆盖分段 %s 且为正整数" % SEGMENTS,
    )
    trigger = data["trigger"]
    _require(
        isinstance(trigger, dict)
        and isinstance(trigger.get("degraded_intervals"), int)
        and isinstance(trigger.get("overtime_incidents"), int),
        "E_POLICY_FIELD",
        "trigger 须含整数 degraded_intervals 与 overtime_incidents",
    )
    if "backup_capacity" in data:
        _require(
            isinstance(data["backup_capacity"], int) and data["backup_capacity"] > 0,
            "E_POLICY_FIELD",
            "backup_capacity 须为正整数",
        )
    adjustment = data.get("adjustment")
    if adjustment is not None:
        _require(
            isinstance(adjustment, dict)
            and isinstance(adjustment.get("effective_from"), int)
            and isinstance(adjustment.get("effective_to"), int)
            and adjustment["effective_from"] >= 0
            and adjustment["effective_to"] > adjustment["effective_from"],
            "E_POLICY_FIELD",
            "adjustment 须含合法生效时间窗 effective_from/effective_to",
        )
        if "time_limits" in adjustment:
            _require(
                isinstance(adjustment["time_limits"], dict)
                and all(
                    isinstance(v, int) and v > 0
                    for v in adjustment["time_limits"].values()
                ),
                "E_POLICY_FIELD",
                "adjustment.time_limits 须为 等级->正整数秒 的映射",
            )
        if "degrade_factor" in adjustment:
            _require(
                isinstance(adjustment["degrade_factor"], (int, float))
                and adjustment["degrade_factor"] >= 1,
                "E_POLICY_FIELD",
                "adjustment.degrade_factor 须为 >=1 的数值",
            )
    return data


def check_levels(flows, policy):
    """警情等级须在时效上限表中存在，否则无法核算。"""
    limits = policy["time_limits"]
    for flow in flows:
        _require(
            flow["level"] in limits,
            "E_POLICY_LEVEL",
            "警情等级 %s 缺少对应时效上限" % flow["level"],
            {"incident_id": flow["id"], "level": flow["level"]},
        )
