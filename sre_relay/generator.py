"""固定种子确定性生成：多源告警事件流、依赖拓扑数据、抑制策略与人工标注真值。

故障场景为人工编排（保证真值明确），随机数仅用于少量时间抖动与来源轮换，
所有产物在同一机器、同一版本下逐字节可复现。
"""

import json
import os

from . import config
from .topology import SERVICES


class SeededRng:
    """纯标准库实现的确定性 LCG，避免依赖 random 的跨版本行为。"""

    def __init__(self, seed):
        self.state = seed & 0xFFFFFFFF

    def next_u32(self):
        self.state = (self.state * 1103515245 + 12345) & 0x7FFFFFFF
        return self.state

    def jitter(self, radius):
        return self.next_u32() % (2 * radius + 1) - radius


FAULT_PHRASE = {
    "critical": "critical alert service down fault failure",
    "major": "major alert request error fault failure",
    "minor": "minor alert latency degradation fault",
    "warning": "warning alert latency baseline deviation fault",
}


def make_label(service, interface, severity):
    name = SERVICES[service]["name"]
    return f"{service.replace('-', ' ')} {name} {interface.replace('/', ' ')} {FAULT_PHRASE[severity]}"


# 人工编排的五起故障：(事件id, 服务, 接口, 基准逻辑时刻, 严重级别)。
INCIDENTS = [
    {
        "incident_id": "I1",
        "root_ranking": [["db", "*"], ["exam-engine", "/grade"], ["exam-api", "/submit"]],
        "ambiguous": False,
        "events": [
            ("A1001", "exam-api", "/submit", 100, "critical"),
            ("A1002", "exam-api", "/submit", 105, "major"),
            ("A1003", "exam-engine", "/grade", 108, "major"),
            ("A1004", "db", "/query", 118, "critical"),
        ],
        "duplicates": {"A1002": "A1001"},
    },
    {
        "incident_id": "I2",
        "root_ranking": [["mq", "*"], ["live-media", "/stream"], ["live-gw", "/push"]],
        "ambiguous": False,
        "events": [
            ("A2001", "live-gw", "/push", 140, "major"),
            ("A2002", "live-gw", "/push", 145, "minor"),
            ("A2003", "live-media", "/stream", 148, "minor"),
            ("A2004", "mq", "/publish", 157, "critical"),
        ],
        "duplicates": {"A2002": "A2001"},
    },
    {
        "incident_id": "I3",
        "root_ranking": [["auth", "*"], ["hw-store", "/write"], ["hw-api", "/upload"]],
        "ambiguous": False,
        "events": [
            ("A3001", "hw-api", "/upload", 200, "major"),
            ("A3002", "hw-api", "/upload", 206, "minor"),
            ("A3003", "hw-store", "/write", 209, "major"),
            ("A3004", "auth", "/login", 218, "critical"),
        ],
        "duplicates": {"A3002": "A3001"},
    },
    {
        "incident_id": "I4",
        "root_ranking": [["db", "*"], ["cfg", "*"], ["exam-engine", "/rules"]],
        "ambiguous": True,
        "ambiguity_tie": [["db", "*"], ["cfg", "*"]],
        "events": [
            ("A4001", "exam-engine", "/rules", 280, "critical"),
            ("A4002", "exam-engine", "/rules", 286, "minor"),
            ("A4003", "db", "/tx", 290, "major"),
            ("A4004", "cfg", "/get", 290, "major"),
        ],
        "duplicates": {"A4002": "A4001"},
    },
    {
        "incident_id": "I5",
        "root_ranking": [["cache", "*"], ["vod-cdn", "/edge"], ["vod-api", "/play"]],
        "ambiguous": False,
        "events": [
            ("A5001", "vod-api", "/play", 350, "major"),
            ("A5002", "vod-api", "/play", 356, "minor"),
            ("A5003", "vod-cdn", "/edge", 358, "major"),
            ("A5004", "cache", "/get", 367, "critical"),
        ],
        "duplicates": {"A5002": "A5001"},
    },
]

# 孤立噪声告警（不属于任何故障）。
NOISE = [
    ("N6001", "live-media", "/transcode", 500, "warning"),
    ("N6002", "hw-store", "/object", 520, "warning"),
    ("N6003", "exam-api", "/status", 540, "warning"),
    ("N6004", "vod-cdn", "/cache", 560, "warning"),
    ("N6005", "live-gw", "/rtc", 580, "warning"),
]

# 归一化冲突素材：多业务域冲突 + 归属缺失。
CONFLICTS = [
    ("X7001", "shared-bus", "/route", 600, "major"),
    ("X7002", "unknown-svc", "/mystery", 610, "warning"),
]

# 跨业务域且无依赖边的对抗样本（同时刻、同级别，专门检验不会被时间窗误抑制）。
ADVERSARIAL = [
    ("Z8001", "vod-cdn", "/edge", 650, "warning"),
    ("Z8002", "hw-api", "/list", 651, "warning"),
]


def _emit_record(rng, spec):
    event_id, service, interface, clock, severity = spec
    jittered = clock + rng.jitter(1)
    label = make_label(service, interface, severity)
    source_kind = ("nms", "agent", "log")[rng.next_u32() % 3]
    if source_kind == "nms":
        record = {
            "alert_id": event_id, "service": service, "interface": interface,
            "logical_clock": jittered, "severity": severity, "label": label,
            "source": "nms",
        }
    elif source_kind == "agent":
        record = {
            "id": event_id, "svc": service, "api": interface,
            "ts": jittered, "level": severity, "msg": label, "source": "agent",
        }
    else:
        record = {
            "event_id": event_id, "target": f"{service}:{interface}",
            "clock": jittered, "sev": severity, "text": label, "source": "log",
        }
    return record


def generate():
    rng = SeededRng(config.SEED)
    specs = []
    for incident in INCIDENTS:
        specs.extend(incident["events"])
    specs.extend(NOISE)
    specs.extend(CONFLICTS)
    specs.extend(ADVERSARIAL)

    records = [_emit_record(rng, spec) for spec in specs]

    ground_truth = {
        "generator_version": config.GENERATOR_VERSION,
        "seed": config.SEED,
        "incidents": [
            {
                "incident_id": item["incident_id"],
                "members": [event[0] for event in item["events"]],
                "root_ranking": item["root_ranking"],
                "ambiguous": item["ambiguous"],
                "ambiguity_tie": item.get("ambiguity_tie", []),
            }
            for item in INCIDENTS
        ],
        "duplicates": {
            event_id: {"kept": kept, "reason": "duplicate"}
            for item in INCIDENTS for event_id, kept in item["duplicates"].items()
        },
        "noise": [spec[0] for spec in NOISE],
        "conflicts": {
            "multi_domain": ["X7001"],
            "missing_attribution": ["X7002"],
        },
        "adversarial_pair": ["Z8001", "Z8002"],
    }

    policy = {
        "generator_version": config.GENERATOR_VERSION,
        "suppression_windows": config.SUPPRESSION_WINDOWS,
        "rule_duplicate": "同服务同接口告警在业务域抑制窗口内重复出现，抑制后续重复告警",
        "rule_derived": "下游服务告警沿依赖路径由同簇上游根因告警解释时，记为衍生告警",
        "hard_guard": "跨业务域且不存在有向依赖边的告警对禁止进入抑制清单",
    }
    return records, ground_truth, policy


def write_outputs(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    records, ground_truth, policy = generate()
    with open(os.path.join(data_dir, "raw_events.json"), "w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2, sort_keys=True)
    with open(os.path.join(data_dir, "ground_truth.json"), "w", encoding="utf-8") as handle:
        json.dump(ground_truth, handle, ensure_ascii=False, indent=2, sort_keys=True)
    with open(os.path.join(data_dir, "suppression_policy.json"), "w", encoding="utf-8") as handle:
        json.dump(policy, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return records, ground_truth, policy
