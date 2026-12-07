from __future__ import annotations

import random
from typing import Any, Dict, List


DEFAULT_SEED = 20261208
EVALUATION_TIME = 180
WINDOW_TICKS = 40


SECTIONS = [
    {"section_id": "S01", "name": "鱼道入口断面", "river": "清溪河", "latitude": 30.12},
    {"section_id": "S02", "name": "洄游通道断面", "river": "清溪河", "latitude": 30.18},
    {"section_id": "S03", "name": "下游监测断面", "river": "清溪河", "latitude": 30.25},
    {"section_id": "S04", "name": "枢纽出口断面", "river": "支流-北港", "latitude": 30.31},
    {"section_id": "S05", "name": "产卵场断面", "river": "支流-南溪", "latitude": 30.36},
    {"section_id": "S06", "name": "补偿放流断面", "river": "主流", "latitude": 30.42},
    {"section_id": "S07", "name": "闸下监测断面", "river": "主流", "latitude": 30.48},
]

CONFIGS = [
    {"config_id": "S01.trigger_threshold", "section_id": "S01", "key": "trigger_threshold", "display_name": "声学触发阈值", "value_type": "float", "unit": "dB"},
    {"config_id": "S02.sampling_rate", "section_id": "S02", "key": "sampling_rate", "display_name": "声学采样率", "value_type": "int", "unit": "Hz"},
    {"config_id": "S03.enable_flag", "section_id": "S03", "key": "enable_flag", "display_name": "采集启用标志", "value_type": "bool", "unit": ""},
    {"config_id": "S04.trigger_threshold", "section_id": "S04", "key": "trigger_threshold", "display_name": "声学触发阈值", "value_type": "float", "unit": "dB"},
    {"config_id": "S05.enable_flag", "section_id": "S05", "key": "enable_flag", "display_name": "采集启用标志", "value_type": "bool", "unit": ""},
    {"config_id": "S06.trigger_threshold", "section_id": "S06", "key": "trigger_threshold", "display_name": "声学触发阈值", "value_type": "float", "unit": "dB"},
    {"config_id": "S07.enable_flag", "section_id": "S07", "key": "enable_flag", "display_name": "采集启用标志", "value_type": "bool", "unit": ""},
]


def _version(event_id: str, config_id: str, version: int, logical_time: int, value: Dict[str, Any],
             parent_version: int | None = None, operator: str = "ops-platform", note: str = "") -> Dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": "version_submit",
        "config_id": config_id,
        "version": version,
        "logical_time": logical_time,
        "parent_version": parent_version,
        "value": value,
        "operator": operator,
        "note": note,
    }


def _withdrawal(event_id: str, config_id: str, logical_time: int, target_version: int, reason: str) -> Dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": "withdraw",
        "config_id": config_id,
        "logical_time": logical_time,
        "target_version": target_version,
        "operator": "ops-change",
        "reason": reason,
    }


def _subscribe(event_id: str, terminal_id: str, config_id: str, logical_time: int,
               expires_at: int, kind: str = "subscribe", note: str = "") -> Dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": kind,
        "terminal_id": terminal_id,
        "config_id": config_id,
        "logical_time": logical_time,
        "expires_at": expires_at,
        "operator": "subscription-service",
        "note": note,
    }


def _delivery(delivery_id: str, terminal_id: str, config_id: str, logical_time: int, kind: str,
              decision_event_id: str, target_version: int | None = None,
              status: str = "delivered", ack_version: int | None = None,
              adaptation_status: str = "applied", error: str | None = None) -> Dict[str, Any]:
    record = {
        "delivery_id": delivery_id,
        "terminal_id": terminal_id,
        "config_id": config_id,
        "logical_time": logical_time,
        "kind": kind,
        "decision_event_id": decision_event_id,
        "target_version": target_version,
        "delivery_status": status,
        "ack_version": ack_version,
        "adaptation_status": adaptation_status,
        "adaptation_error": error,
    }
    if kind == "withdraw":
        record["ack_event_id"] = decision_event_id
    return record


def build_canonical_events() -> Dict[str, List[Dict[str, Any]]]:
    version_events = [
        # S01：撤回 v3 后恢复 v4；两个终端分别遗漏恢复通知、适配失败。
        _version("V101", "S01.trigger_threshold", 1, 10, {"threshold_db": 12.0, "sensitivity": "medium"}),
        _version("V102", "S01.trigger_threshold", 2, 20, {"threshold_db": 15.0}, parent_version=1),
        _version("V103", "S01.trigger_threshold", 3, 30, {"threshold_db": 18.0, "sensitivity": "high"}, parent_version=2,
                  note="误报较多的高敏感阈值"),
        _version("V104", "S01.trigger_threshold", 4, 110, {"threshold_db": 16.5, "sensitivity": "calibrated"},
                  parent_version=2, operator="ops-li", note="撤回后沿稳定 v2 恢复校准阈值"),

        # S02：撤回 v2 后恢复 v3；过期订阅终端仍残留 v2，但谱系有替代。
        _version("V201", "S02.sampling_rate", 1, 12, {"sample_rate_hz": 4}),
        _version("V202", "S02.sampling_rate", 2, 22, {"sample_rate_hz": 8}, parent_version=1),
        _version("V203", "S02.sampling_rate", 3, 85, {"sample_rate_hz": 12}, parent_version=1,
                  note="撤回旧采样率后恢复为 12Hz"),

        # S03：唯一版本撤回且无替代，旧读终端导致墓碑延迟。
        _version("V301", "S03.enable_flag", 1, 15, {"enabled": True, "debounce_ms": 500}),

        # S04：重复版本号、父版本不可解析、时刻倒退与正常 v3 混合。
        _version("V401", "S04.trigger_threshold", 1, 10, {"threshold_db": 10.0}),
        _version("V402", "S04.trigger_threshold", 2, 20, {"threshold_db": 14.0}, parent_version=1),
        _version("V403", "S04.trigger_threshold", 2, 25, {"threshold_db": 14.2}, parent_version=1,
                  note="重复版本号乱序到达记录"),
        _version("V404", "S04.trigger_threshold", 9, 30, {"threshold_db": 17.0}, parent_version=99,
                  note="父版本不存在"),
        _version("V405", "S04.trigger_threshold", 4, 18, {"threshold_db": 13.0}, parent_version=2,
                  note="子版本逻辑时刻早于父版本"),
        _version("V406", "S04.trigger_threshold", 3, 35, {"threshold_db": 19.0}, parent_version=2),
        _version("V407", "S04.trigger_threshold", 3, 40, {"threshold_db": 19.1}, parent_version=2,
                  note="v3 的第二条重复记录"),

        # S05：正常新增配置；T-S05-B 中途订阅且未收到首版通知。
        _version("V501", "S05.enable_flag", 1, 15, {"enabled": True}),
        _version("V502", "S05.enable_flag", 2, 25, {"enabled": True, "mode": "active"}, parent_version=1),

        # S06：v3 提交父版本不可解析而被拒绝，但投递侧出现了指向 v3 的记录。
        _version("V601", "S06.trigger_threshold", 1, 10, {"threshold_db": 11.0}),
        _version("V602", "S06.trigger_threshold", 2, 20, {"threshold_db": 13.0}, parent_version=1),
        _version("V603", "S06.trigger_threshold", 3, 130, {"threshold_db": 14.5}, parent_version=99,
                  note="提交校验失败但下游曾尝试分发"),

        # S07：无任何旧读引用的撤回墓碑，可正常清理。
        _version("V701", "S07.enable_flag", 1, 12, {"enabled": True}),
    ]

    withdrawal_events = [
        _withdrawal("W101", "S01.trigger_threshold", 70, 3, "撤回误报率过高的 v3 触发阈值"),
        _withdrawal("W201", "S02.sampling_rate", 45, 2, "撤回已废弃的 8Hz 采样率版本"),
        _withdrawal("W301", "S03.enable_flag", 60, 1, "启用标志语义变更，旧标志撤回且暂无替代"),
        _withdrawal("W401", "S04.trigger_threshold", 75, 3, "撤回 S04 v3 高阈值版本"),
        _withdrawal("W701", "S07.enable_flag", 70, 1, "闸下断面启用标志下线"),
    ]

    subscription_events = [
        _subscribe("SUB-S01-A", "T-S01-A", "S01.trigger_threshold", 5, 220),
        _subscribe("SUB-S01-B", "T-S01-B", "S01.trigger_threshold", 5, 220),
        _subscribe("SUB-S01-C", "T-S01-C", "S01.trigger_threshold", 6, 220),
        _subscribe("SUB-S02-A-1", "T-S02-A", "S02.sampling_rate", 8, 210),
        _subscribe("SUB-S02-A-2", "T-S02-A", "S02.sampling_rate", 100, 240, kind="renew"),
        _subscribe("SUB-S02-B", "T-S02-B", "S02.sampling_rate", 95, 230,
                   note="终端在撤回与恢复之后中途订阅"),
        _subscribe("SUB-S02-C", "T-S02-C", "S02.sampling_rate", 5, 70),
        _subscribe("SUB-S03-A", "T-S03-A", "S03.enable_flag", 10, 80),
        _subscribe("SUB-S03-B-1", "T-S03-B", "S03.enable_flag", 10, 200),
        _subscribe("SUB-S03-B-2", "T-S03-B", "S03.enable_flag", 65, 200, kind="unsubscribe"),
        _subscribe("SUB-S04-A", "T-S04-A", "S04.trigger_threshold", 10, 220),
        _subscribe("SUB-S04-B", "T-S04-B", "S04.trigger_threshold", 12, 220),
        _subscribe("SUB-S05-A", "T-S05-A", "S05.enable_flag", 10, 220),
        _subscribe("SUB-S05-B", "T-S05-B", "S05.enable_flag", 30, 220,
                   note="产卵场终端中途订阅，尚无读版本"),
        _subscribe("SUB-S06-A", "T-S06-A", "S06.trigger_threshold", 5, 230),
        _subscribe("SUB-S07-A", "T-S07-A", "S07.enable_flag", 100, 220,
                   note="撤回发生后才订阅的新终端"),
    ]

    delivery_records = [
        _delivery("D-S01-A-V3", "T-S01-A", "S01.trigger_threshold", 31, "modify", "V103", 3, ack_version=3),
        _delivery("D-S01-B-V4", "T-S01-B", "S01.trigger_threshold", 112, "modify", "V104", 4, ack_version=4),
        _delivery("D-S01-C-V4", "T-S01-C", "S01.trigger_threshold", 112, "modify", "V104", 4,
                  ack_version=4, adaptation_status="failed",
                  error="READ_ADAPTATION_FAILED: threshold schema calibration rejected; reader remains v3"),
        _delivery("D-S02-A-V3", "T-S02-A", "S02.sampling_rate", 86, "modify", "V203", 3, ack_version=3),
        _delivery("D-S02-B-V3", "T-S02-B", "S02.sampling_rate", 96, "add", "V203", 3, ack_version=3),
        _delivery("D-S02-C-V2", "T-S02-C", "S02.sampling_rate", 23, "modify", "V202", 2, ack_version=2),
        _delivery("D-S03-A-V1", "T-S03-A", "S03.enable_flag", 16, "add", "V301", 1, ack_version=1),
        _delivery("D-S03-B-V1", "T-S03-B", "S03.enable_flag", 16, "add", "V301", 1, ack_version=1),
        _delivery("D-S04-A-W401", "T-S04-A", "S04.trigger_threshold", 76, "withdraw", "W401", None),
        _delivery("D-S04-B-W401", "T-S04-B", "S04.trigger_threshold", 76, "withdraw", "W401", None),
        _delivery("D-S05-A-V2", "T-S05-A", "S05.enable_flag", 26, "modify", "V502", 2, ack_version=2),
        _delivery("D-S06-A-V2", "T-S06-A", "S06.trigger_threshold", 21, "modify", "V602", 2, ack_version=2),
        _delivery("D-S06-A-V3-REJECTED", "T-S06-A", "S06.trigger_threshold", 131, "modify", "V603", 3, ack_version=3),
        _delivery("D-S07-A-W701", "T-S07-A", "S07.enable_flag", 101, "withdraw", "W701", None),
    ]

    terminal_snapshots = [
        {"terminal_id": "T-S01-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S01.trigger_threshold": 3},
         "effective_states": {"S01.trigger_threshold": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S01-B", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S01.trigger_threshold": 4},
         "effective_states": {"S01.trigger_threshold": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S01-C", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S01.trigger_threshold": 3},
         "effective_states": {"S01.trigger_threshold": "active"},
         "adaptation_errors": {"S01.trigger_threshold": "READ_ADAPTATION_FAILED: 新阈值校准字段适配失败，读版本回退 v3"}},
        {"terminal_id": "T-S02-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S02.sampling_rate": 3},
         "effective_states": {"S02.sampling_rate": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S02-B", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S02.sampling_rate": 3},
         "effective_states": {"S02.sampling_rate": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S02-C", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S02.sampling_rate": 2},
         "effective_states": {"S02.sampling_rate": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S03-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S03.enable_flag": 1},
         "effective_states": {"S03.enable_flag": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S03-B", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S03.enable_flag": 1},
         "effective_states": {"S03.enable_flag": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S04-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S04.trigger_threshold": None},
         "effective_states": {"S04.trigger_threshold": "withdrawn"}, "adaptation_errors": {}},
        {"terminal_id": "T-S04-B", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S04.trigger_threshold": None},
         "effective_states": {"S04.trigger_threshold": "withdrawn"}, "adaptation_errors": {}},
        {"terminal_id": "T-S05-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S05.enable_flag": 2},
         "effective_states": {"S05.enable_flag": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S05-B", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S05.enable_flag": None},
         "effective_states": {"S05.enable_flag": "absent"}, "adaptation_errors": {}},
        {"terminal_id": "T-S06-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S06.trigger_threshold": 3},
         "effective_states": {"S06.trigger_threshold": "active"}, "adaptation_errors": {}},
        {"terminal_id": "T-S07-A", "reported_at": EVALUATION_TIME,
         "effective_versions": {"S07.enable_flag": None},
         "effective_states": {"S07.enable_flag": "withdrawn"}, "adaptation_errors": {}},
    ]

    terminals = [
        {"terminal_id": "T-S01-A", "section_id": "S01", "name": "入口-A声学终端", "model": "ACQ-200",
         "read_versions": {"S01.trigger_threshold": 3}},
        {"terminal_id": "T-S01-B", "section_id": "S01", "name": "入口-B声学终端", "model": "ACQ-200",
         "read_versions": {"S01.trigger_threshold": 4}},
        {"terminal_id": "T-S01-C", "section_id": "S01", "name": "入口-C声学终端", "model": "ACQ-310",
         "read_versions": {"S01.trigger_threshold": 3}},
        {"terminal_id": "T-S02-A", "section_id": "S02", "name": "通道-A声学终端", "model": "ACQ-200",
         "read_versions": {"S02.sampling_rate": 3}},
        {"terminal_id": "T-S02-B", "section_id": "S02", "name": "通道-B中途终端", "model": "ACQ-310",
         "read_versions": {"S02.sampling_rate": 3}},
        {"terminal_id": "T-S02-C", "section_id": "S02", "name": "通道-C过期订阅终端", "model": "ACQ-100",
         "read_versions": {"S02.sampling_rate": 2}},
        {"terminal_id": "T-S03-A", "section_id": "S03", "name": "下游-A旧读终端", "model": "ACQ-100",
         "read_versions": {"S03.enable_flag": 1}},
        {"terminal_id": "T-S03-B", "section_id": "S03", "name": "下游-B退订终端", "model": "ACQ-100",
         "read_versions": {"S03.enable_flag": 1}},
        {"terminal_id": "T-S04-A", "section_id": "S04", "name": "枢纽-A声学终端", "model": "ACQ-200",
         "read_versions": {"S04.trigger_threshold": 3}},
        {"terminal_id": "T-S04-B", "section_id": "S04", "name": "枢纽-B声学终端", "model": "ACQ-200",
         "read_versions": {"S04.trigger_threshold": 3}},
        {"terminal_id": "T-S05-A", "section_id": "S05", "name": "产卵场-A终端", "model": "ACQ-310",
         "read_versions": {"S05.enable_flag": 2}},
        {"terminal_id": "T-S05-B", "section_id": "S05", "name": "产卵场-B中途终端", "model": "ACQ-310",
         "read_versions": {}},
        {"terminal_id": "T-S06-A", "section_id": "S06", "name": "放流-A终端", "model": "ACQ-400",
         "read_versions": {"S06.trigger_threshold": 2}},
        {"terminal_id": "T-S07-A", "section_id": "S07", "name": "闸下-A新订阅终端", "model": "ACQ-200",
         "read_versions": {}},
    ]

    return {
        "version_events": version_events,
        "withdrawal_events": withdrawal_events,
        "subscription_events": subscription_events,
        "delivery_records": delivery_records,
        "terminal_snapshots": terminal_snapshots,
        "terminals": terminals,
    }


def build_ground_truth(seed: int) -> Dict[str, Any]:
    return {
        "schema_version": "fishway-ground-truth/1",
        "seed": seed,
        "evaluation_logical_time": EVALUATION_TIME,
        "coverage": {
            "out_of_order_submission": ["V101-V104 arrival list is shuffled by seeded RNG"],
            "duplicate_version": ["V403 duplicates V402", "V407 duplicates V406"],
            "withdraw_then_recover": ["S01.trigger_threshold W101@70 -> V104@110", "S02.sampling_rate W201@45 -> V203@85"],
            "mid_subscription": ["T-S02-B subscribes@95", "T-S05-B subscribes@30", "T-S07-A subscribes@100"],
            "protected_reference": ["T-S01-A", "T-S01-C", "T-S04-A", "T-S04-B"],
            "cleanup_with_residual_alternative": ["T-S02-C"],
            "cleanup_without_reference": ["S07.enable_flag"],
            "delayed_missing_alternative": ["T-S03-A", "T-S03-B"],
            "reconciliation_causes": {
                "VERSION_SUBMISSION_MISSING": ["T-S06-A"],
                "NOTIFICATION_MISSED": ["T-S01-A", "T-S05-B"],
                "READ_VERSION_ADAPTATION_FAILED": ["T-S01-C"],
            },
        },
        "expected_lineage": {
            "S01.trigger_threshold": {
                "current_state": "active", "current_version": 4, "source_version": 2,
                "inheritance_chain": [1, 2, 4], "accepted_versions": [1, 2, 3, 4],
                "rejections": [],
            },
            "S02.sampling_rate": {
                "current_state": "active", "current_version": 3, "source_version": 1,
                "inheritance_chain": [1, 3], "accepted_versions": [1, 2, 3],
                "rejections": [],
            },
            "S03.enable_flag": {
                "current_state": "withdrawn", "current_version": None, "source_version": None,
                "inheritance_chain": [], "accepted_versions": [1],
                "withdrawal_event_id": "W301", "withdrawn_at": 60,
                "rejections": [],
            },
            "S04.trigger_threshold": {
                "current_state": "withdrawn", "current_version": None, "source_version": None,
                "inheritance_chain": [], "accepted_versions": [1, 2, 3],
                "withdrawal_event_id": "W401", "withdrawn_at": 75,
                "rejections": [
                    {"event_id": "V403", "code": "DUPLICATE_VERSION"},
                    {"event_id": "V404", "code": "PARENT_UNRESOLVABLE"},
                    {"event_id": "V405", "code": "LOGICAL_TIME_REGRESSION"},
                    {"event_id": "V407", "code": "DUPLICATE_VERSION"},
                ],
            },
            "S05.enable_flag": {
                "current_state": "active", "current_version": 2, "source_version": 1,
                "inheritance_chain": [1, 2], "accepted_versions": [1, 2], "rejections": [],
            },
            "S06.trigger_threshold": {
                "current_state": "active", "current_version": 2, "source_version": 1,
                "inheritance_chain": [1, 2], "accepted_versions": [1, 2],
                "rejections": [{"event_id": "V603", "code": "PARENT_UNRESOLVABLE"}],
            },
            "S07.enable_flag": {
                "current_state": "withdrawn", "current_version": None, "source_version": None,
                "inheritance_chain": [], "accepted_versions": [1],
                "withdrawal_event_id": "W701", "withdrawn_at": 70, "rejections": [],
            },
        },
        "expected_notifications": [
            {"terminal_id": "T-S01-A", "config_id": "S01.trigger_threshold", "kind": "modify",
             "from_version": 3, "to_version": 4, "decision_event_id": "V104",
             "decision_logical_time": 110, "decision_basis_code": "WITHDRAW_THEN_RESUBMIT_WINS"},
            {"terminal_id": "T-S01-C", "config_id": "S01.trigger_threshold", "kind": "modify",
             "from_version": 3, "to_version": 4, "decision_event_id": "V104",
             "decision_logical_time": 110, "decision_basis_code": "WITHDRAW_THEN_RESUBMIT_WINS"},
            {"terminal_id": "T-S04-A", "config_id": "S04.trigger_threshold", "kind": "withdraw",
             "from_version": 3, "to_version": None, "decision_event_id": "W401",
             "decision_logical_time": 75, "decision_basis_code": "WITHDRAW_ONLY"},
            {"terminal_id": "T-S04-B", "config_id": "S04.trigger_threshold", "kind": "withdraw",
             "from_version": 3, "to_version": None, "decision_event_id": "W401",
             "decision_logical_time": 75, "decision_basis_code": "WITHDRAW_ONLY"},
            {"terminal_id": "T-S05-B", "config_id": "S05.enable_flag", "kind": "add",
             "from_version": None, "to_version": 2, "decision_event_id": "V502",
             "decision_logical_time": 25, "decision_basis_code": "FIRST_SUBSCRIPTION_ADD"},
            {"terminal_id": "T-S07-A", "config_id": "S07.enable_flag", "kind": "withdraw",
             "from_version": None, "to_version": None, "decision_event_id": "W701",
             "decision_logical_time": 70, "decision_basis_code": "SUBSCRIPTION_AFTER_WITHDRAWAL"},
        ],
        "expected_tombstones": {
            "TMB:S01.trigger_threshold:W101": {
                "config_id": "S01.trigger_threshold", "withdrawal_event_id": "W101",
                "withdrawn_at": 70, "target_version": 3, "live_ref_count": 2,
                "status": "protected", "decision_code": "LIVE_READ_REFERENCE",
                "protected_terminal_ids": ["T-S01-A", "T-S01-C"],
                "residual_terminal_ids": ["T-S01-A", "T-S01-C"],
                "alternative_ok": True, "cleaned_at_logical_time": None,
            },
            "TMB:S02.sampling_rate:W201": {
                "config_id": "S02.sampling_rate", "withdrawal_event_id": "W201",
                "withdrawn_at": 45, "target_version": 2, "live_ref_count": 0,
                "status": "cleaned", "decision_code": "CLEANED",
                "protected_terminal_ids": [], "residual_terminal_ids": ["T-S02-C"],
                "alternative_ok": True, "cleaned_at_logical_time": EVALUATION_TIME,
                "residual_alternative": {"terminal_id": "T-S02-C", "version": 3, "event_id": "V203"},
            },
            "TMB:S03.enable_flag:W301": {
                "config_id": "S03.enable_flag", "withdrawal_event_id": "W301",
                "withdrawn_at": 60, "target_version": 1, "live_ref_count": 0,
                "status": "delayed", "decision_code": "ALTERNATIVE_CONFIG_MISSING",
                "protected_terminal_ids": [], "residual_terminal_ids": ["T-S03-A", "T-S03-B"],
                "alternative_ok": False, "cleaned_at_logical_time": None,
            },
            "TMB:S04.trigger_threshold:W401": {
                "config_id": "S04.trigger_threshold", "withdrawal_event_id": "W401",
                "withdrawn_at": 75, "target_version": 3, "live_ref_count": 2,
                "status": "protected", "decision_code": "LIVE_READ_REFERENCE",
                "protected_terminal_ids": ["T-S04-A", "T-S04-B"],
                "residual_terminal_ids": ["T-S04-A", "T-S04-B"],
                "alternative_ok": False, "cleaned_at_logical_time": None,
                "note": "存活引用优先保护；撤回后无活跃替代，若未来引用归零将进入延迟分支",
            },
            "TMB:S07.enable_flag:W701": {
                "config_id": "S07.enable_flag", "withdrawal_event_id": "W701",
                "withdrawn_at": 70, "target_version": 1, "live_ref_count": 0,
                "status": "cleaned", "decision_code": "CLEANED",
                "protected_terminal_ids": [], "residual_terminal_ids": [],
                "alternative_ok": True, "cleaned_at_logical_time": EVALUATION_TIME,
            },
        },
        "expected_reconciliation": {
            "consistent_active_count": 7,
            "inconsistent": [
                {"terminal_id": "T-S01-A", "config_id": "S01.trigger_threshold",
                 "attribution": "NOTIFICATION_MISSED"},
                {"terminal_id": "T-S01-C", "config_id": "S01.trigger_threshold",
                 "attribution": "READ_VERSION_ADAPTATION_FAILED"},
                {"terminal_id": "T-S05-B", "config_id": "S05.enable_flag",
                 "attribution": "NOTIFICATION_MISSED"},
                {"terminal_id": "T-S06-A", "config_id": "S06.trigger_threshold",
                 "attribution": "VERSION_SUBMISSION_MISSING"},
            ],
        },
    }


def generate_sample(seed: int = DEFAULT_SEED) -> Dict[str, Any]:
    rng = random.Random(seed)
    events = build_canonical_events()
    version_events = list(events["version_events"])
    rng.shuffle(version_events)

    sample = {
        "schema_version": "fishway-sample/1",
        "generator": {
            "name": "deterministic_fishway_sample_generator",
            "seed": seed,
            "rng": "random.Random",
            "arrival_order": "version_events_shuffled_by_seed",
            "coverage": [
                "乱序提交", "重复版本号", "撤回后恢复", "终端中途订阅",
                "有存活读引用", "无读引用", "清理时残留旧读且有替代", "无替代延迟清理",
            ],
        },
        "evaluation_logical_time": EVALUATION_TIME,
        "policy": {
            "seed": seed,
            "tombstone_window_ticks": WINDOW_TICKS,
            "default_subscription_ttl_ticks": 120,
            "logical_clock": "monotonic_commit_tick",
        },
        "sections": SECTIONS,
        "configs": CONFIGS,
        "terminals": events["terminals"],
        "version_events": version_events,
        "withdrawal_events": events["withdrawal_events"],
        "subscription_events": events["subscription_events"],
        "delivery_records": events["delivery_records"],
        "terminal_snapshots": events["terminal_snapshots"],
    }
    return sample


def generate_bundle(seed: int = DEFAULT_SEED) -> tuple[Dict[str, Any], Dict[str, Any]]:
    return generate_sample(seed), build_ground_truth(seed)
