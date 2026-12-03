"""固定种子样本生成器。

产出内容：
- 终端清单（含检测项目与当前固件）；
- 12 个服务实例（6 个接收服务、3 个存储实例、3 个鉴权实例）的逐逻辑时刻
  异构固件探测记录，包含同刻重复、冲突、补传与畸形行；
- 依赖声明（接收服务 -> 存储/鉴权实例）；
- 按提交顺序组织的资料交接请求（故意乱序插入，由调度层排序）。

所有“工况剧本”都是确定性的，种子只影响抖动、补丁版本、终端轮换与随机补传，
因此同一种子两次生成逐字节一致的业务字段。
"""

from __future__ import annotations

import random
from typing import Any, Optional

from .timeutil import base_clock, to_iso_cst

SEED_DEFAULT = 42
TICK_SECONDS = 10
N_TICKS = 18

BASE_TIME = base_clock(2026, 12, 3, 8, 0, 0)
CHANGE_TIME = BASE_TIME + 6 * TICK_SECONDS      # 08:01:00，阈值参数变更时刻
GATE_EVAL_TIME = BASE_TIME + 17 * TICK_SECONDS  # 08:02:50，批次观测末端

PROJECT_NAMES = {
    "REBOUND": "强度回弹检测",
    "RADIO": "放射性核素计数",
    "MOISTURE": "含水率检测",
    "INFRA": "基础设施探测",
}

TERMINALS: list[dict[str, str]] = [
    {"terminal_id": "T-EAST-01", "project_id": "REBOUND", "site": "东郊检测站", "firmware": "3.0.1"},
    {"terminal_id": "T-EAST-02", "project_id": "RADIO", "site": "东郊检测站", "firmware": "2.1.3"},
    {"terminal_id": "T-WEST-01", "project_id": "MOISTURE", "site": "西郊检测站", "firmware": "1.2.7"},
    {"terminal_id": "T-WEST-02", "project_id": "REBOUND", "site": "西郊检测站", "firmware": "3.0.0"},
    {"terminal_id": "T-NORTH-01", "project_id": "RADIO", "site": "北站检测站", "firmware": "2.1.0"},
    {"terminal_id": "T-NORTH-02", "project_id": "MOISTURE", "site": "北站检测站", "firmware": "1.2.5"},
    {"terminal_id": "T-SOUTH-01", "project_id": "REBOUND", "site": "南站检测站", "firmware": "3.0.2"},
    {"terminal_id": "T-SOUTH-02", "project_id": "RADIO", "site": "南站检测站", "firmware": "1.2.9"},
    {"terminal_id": "T-CENT-01", "project_id": "MOISTURE", "site": "中心检测站", "firmware": "2.1.4"},
    {"terminal_id": "T-HARB-01", "project_id": "REBOUND", "site": "港站检测站", "firmware": "3.0.1"},
    {"terminal_id": "T-MON-01", "project_id": "INFRA", "site": "运维探测组", "firmware": "2.1.3"},
    {"terminal_id": "T-MON-02", "project_id": "INFRA", "site": "运维探测组", "firmware": "1.2.8"},
]

TERMINAL_PROJECT = {t["terminal_id"]: t["project_id"] for t in TERMINALS}

# (instance_id, kind, 中文名, 拉起时刻偏移秒 or None, 可用终端池)
INSTANCES: list[tuple[str, str, str, Optional[int], list[str]]] = [
    ("recv-east-01", "receiver", "东郊接收服务", 0, ["T-EAST-01", "T-EAST-02"]),
    ("recv-west-02", "receiver", "西郊接收服务", 10, ["T-WEST-01", "T-WEST-02"]),
    ("recv-north-03", "receiver", "北站接收服务", 60, ["T-NORTH-01", "T-NORTH-02"]),
    ("recv-south-04", "receiver", "南站接收服务", 30, ["T-SOUTH-01", "T-SOUTH-02"]),
    ("recv-central-05", "receiver", "中心接收服务", 30, ["T-CENT-01"]),
    ("recv-harbor-06", "receiver", "港站接收服务", 155, ["T-HARB-01"]),
    ("store-primary", "storage", "主存储实例", None, ["T-MON-01", "T-MON-02"]),
    ("store-standby", "storage", "备用存储实例", None, ["T-MON-01", "T-MON-02"]),
    ("store-cold", "storage", "冷备存储实例", None, ["T-MON-01", "T-MON-02"]),
    ("auth-main", "auth", "主鉴权实例", None, ["T-MON-01", "T-MON-02"]),
    ("auth-backup", "auth", "备鉴权实例", None, ["T-MON-01", "T-MON-02"]),
    ("auth-broken", "auth", "故障鉴权实例", None, ["T-MON-01", "T-MON-02"]),
]

INSTANCE_KIND = {iid: kind for iid, kind, _, _, _ in INSTANCES}
INSTANCE_NAME = {iid: name for iid, _, name, _, _ in INSTANCES}
INSTANCE_START_OFFSET = {iid: off for iid, _, _, off, _ in INSTANCES}


# 逐 tick 的工况剧本：OK / SLOW / TMO(504+超时标记) / E500 / E503 / E429
PROFILES: dict[str, list[str]] = {
    "recv-east-01": ["OK", "OK", "OK", "E500", "E500", "OK", "OK", "SLOW", "OK",
                      "OK", "OK", "OK", "OK", "OK", "OK", "OK", "OK", "OK"],
    "recv-west-02": ["OK", "OK", "TMO", "E503", "OK", "OK", "OK", "OK", "E500",
                     "OK", "OK", "OK", "OK", "OK", "OK", "OK", "OK", "OK"],
    "recv-north-03": ["OK"] * 10 + ["E500", "E500"] + ["OK"] * 6,
    "recv-south-04": ["OK", "OK", "E500", "E500"] + ["OK"] * 14,
    "recv-central-05": ["OK"] * 6 + ["TMO"] + ["OK"] * 11,
    "recv-harbor-06": ["OK"] * N_TICKS,
    # 主存储：长时间恢复，直到 tick15 才达到降级
    "store-primary": ["TMO", "E500", "TMO", "E500", "TMO", "E500",
                     "TMO", "E500", "TMO", "E500", "TMO", "E500",
                     "TMO", "E503", "OK", "OK", "OK", "OK"],
    # 备用存储：tick0-1 抖动，tick2 起恢复
    "store-standby": ["E503", "TMO"] + ["OK"] * 16,
    # 冷备存储：到观测末端仍处于不健康恢复中
    "store-cold": ["TMO", "E503"] * 9,
    # 主鉴权：tick0-2 故障，tick2 当刻降至降级
    "auth-main": ["TMO", "E500", "E503"] + ["OK"] * 15,
    # 备鉴权：仅 tick0 单次 500，之后一直健康
    "auth-backup": ["E500"] + ["OK"] * 17,
    # 故障鉴权：全程持续失败
    "auth-broken": ["E500", "TMO"] * 9,
}


DEPENDENCIES: list[dict[str, Any]] = [
    {"receiver": "recv-east-01", "depends_on": ["store-standby", "auth-main"]},
    {"receiver": "recv-west-02", "depends_on": ["store-standby", "auth-backup"]},
    {"receiver": "recv-north-03", "depends_on": ["store-primary", "auth-backup"]},
    {"receiver": "recv-south-04", "depends_on": ["auth-broken"]},
    {"receiver": "recv-central-05", "depends_on": ["store-standby", "auth-main"]},
    {"receiver": "recv-harbor-06", "depends_on": ["store-cold"]},
]


# 资料交接请求：故意乱序给出，调度层按提交时刻排序。
# (request_id, target, 提交偏移秒, 项目, 包数)
REQUEST_SCRIPT: list[tuple[str, str, int, str, int]] = [
    ("HO-20261203-007", "recv-central-05", 25, "MOISTURE", 4),
    ("HO-20261203-001", "recv-east-01", 15, "REBOUND", 2),
    ("HO-20261203-004", "recv-north-03", 95, "MOISTURE", 7),
    ("HO-20261203-009", "recv-east-01", 45, "REBOUND", 3),
    ("HO-20261203-002", "recv-west-02", 15, "RADIO", 5),
    ("HO-20261203-011", "recv-harbor-06", 165, "REBOUND", 6),
    ("HO-20261203-005", "recv-south-04", 45, "REBOUND", 2),
    ("HO-20261203-008", "recv-west-02", 55, "RADIO", 4),
    ("HO-20261203-003", "recv-central-05", 70, "MOISTURE", 8),
    ("HO-20261203-010", "recv-east-01", 120, "RADIO", 3),
    ("HO-20261203-006", "recv-north-03", 130, "MOISTURE", 5),
    ("HO-20261203-012", "recv-central-05", 150, "MOISTURE", 2),
    ("HO-20261203-013", "recv-west-02", 35, "RADIO", 6),
]


# 剧本化冲突注入：(instance, tick) -> 注入行规格
# 每项：primary_family/primary_fw 可强制主记录方言；extra 为额外冲突/重复行。
CONFLICT_SCRIPT: dict[tuple[str, int], dict[str, Any]] = {
    # 完全重复补传：R1 tick0 主记录后追加原样副本
    ("recv-east-01", 0): {"kind": "exact_duplicate"},
    # 旧固件低优先级却报 500，新固件主记录报 200 -> 固件优先级决定保留新固件
    ("recv-east-01", 8): {
        "kind": "cross_fw_severe_loser",
        "extra_family": "v1", "extra_fw": "1.0.0", "extra_key": "E500",
    },
    # 同固件 2.1.3：主记录 503 与补传 200 冲突 -> 响应码严重度决定保留 503
    ("recv-west-02", 3): {
        "kind": "same_fw_severity",
        "primary_family": "v2", "primary_fw": "2.1.3",
        "extra_family": "v2", "extra_fw": "2.1.3", "extra_key": "OK",
        "extra_terminal": "T-WEST-01",
    },
    # 同固件 3.0.1：超时标记冲突 -> 严重度 504 胜出
    ("store-standby", 1): {
        "kind": "same_fw_timeout_conflict",
        "primary_family": "v3", "primary_fw": "3.0.1",
        "extra_family": "v3", "extra_fw": "3.0.1", "extra_key": "OK",
        "extra_terminal": "T-MON-02",
    },
    # 高版本固件 3.0.9 的良性记录覆盖旧固件 1.2.0 的 503（固件优先级优先于严重度）
    ("store-cold", 17): {
        "kind": "new_fw_overrides_severe",
        "primary_family": "v1", "primary_fw": "1.2.0",
        "extra_family": "v3", "extra_fw": "3.0.9", "extra_key": "OK",
        "extra_terminal": "T-MON-01",
    },
}


def _outcome_spec(key: str, rng: random.Random) -> tuple[int, bool, float]:
    if key == "OK":
        return 200, False, rng.uniform(25, 140)
    if key == "SLOW":
        return 200, False, rng.uniform(650, 1800)
    if key == "E429":
        return 429, False, rng.uniform(40, 200)
    if key == "E500":
        return 500, False, rng.uniform(120, 420)
    if key == "E503":
        return 503, False, rng.uniform(150, 500)
    if key == "TMO":
        return 504, True, rng.uniform(2600, 5200)
    raise ValueError(f"未知工况键: {key}")


def _firmware_patch(family: str, rng: random.Random) -> str:
    major = {"v1": 1, "v2": 2, "v3": 3}[family]
    minor = {"v1": 2, "v2": 1, "v3": 0}[family]
    return f"{major}.{minor}.{rng.randint(0, 9)}"


def render_raw(family: str, *, terminal_id: str, project_id: str, instance_id: str,
               logical_time: int, firmware: str, code: int, is_timeout: bool,
               latency_ms: float, rng: Optional[random.Random] = None) -> dict[str, Any]:
    """按指定固件方言渲染一条原始记录（字段改名 + 单位差异）。"""
    rng = rng or random.Random(0)
    if family == "v1":
        return {
            "terminal_sn": terminal_id,
            "item_code": project_id,
            "service_id": instance_id,
            "probe_time": logical_time,                      # 秒级 epoch（数值）
            "fw_version": firmware,
            "resp_code": code if rng.random() < 0.5 else str(code),
            "latency_ms": round(latency_ms, 1),             # 毫秒
            "timeout": 1 if is_timeout else 0,
        }
    if family == "v2":
        return {
            "terminal_id": terminal_id,
            "project_id": project_id,
            "instance_id": instance_id,
            "logical_ts": logical_time * 1000 + rng.randint(0, 999),  # 毫秒 epoch
            "firmware": firmware,
            "code": code,
            "rtt_us": int(round(latency_ms * 1000)),         # 微秒
            "timed_out": bool(is_timeout),
        }
    if family == "v3":
        status_token = {
            200: "OK", 429: "RATE_LIMITED", 500: "ERROR",
            502: "BAD_GATEWAY", 503: "UNAVAILABLE", 504: "TIMEOUT",
        }[code]
        return {
            "tid": terminal_id,
            "proj": project_id,
            "svc": instance_id,
            "ts": to_iso_cst(logical_time),                  # ISO-8601（+08:00）
            "fw_ver": firmware,
            "status": status_token,
            "delay_ms": round(latency_ms, 2),                # 毫秒（浮点）
            "timeout_flag": "Y" if is_timeout else "N",
        }
    raise ValueError(f"未知固件方言: {family}")


def _malformed_batch() -> list[dict[str, Any]]:
    """10 条缺失/非法记录，每条都带可识别的终端标识（或显式占位）。"""
    t = BASE_TIME + 100
    return [
        # 1 固件版本字段整体缺失
        {"terminal_sn": "T-BAD-01", "item_code": "REBOUND", "service_id": "recv-east-01",
         "probe_time": t, "resp_code": 200, "latency_ms": 12.0, "timeout": 0},
        # 2 终端标识缺失
        {"fw_version": "1.2.0", "item_code": "RADIO", "service_id": "recv-west-02",
         "probe_time": t, "resp_code": 200, "latency_ms": 18.0, "timeout": 0},
        # 3 检测项目缺失（v2 方言）
        {"terminal_id": "T-BAD-03", "instance_id": "recv-north-03",
         "logical_ts": t * 1000, "firmware": "2.1.0", "code": 200,
         "rtt_us": 1500, "timed_out": False},
        # 4 探测逻辑时刻缺失（v3 方言）
        {"tid": "T-BAD-04", "proj": "MOISTURE", "svc": "recv-south-04",
         "fw_ver": "3.0.0", "status": "OK", "delay_ms": 22.5, "timeout_flag": "N"},
        # 5 响应码非法（未知码 999）
        {"terminal_sn": "T-BAD-05", "item_code": "REBOUND", "service_id": "recv-east-01",
         "probe_time": t, "fw_version": "1.2.3", "resp_code": "999",
         "latency_ms": 30.0, "timeout": 0},
        # 6 时延为负（微秒字段）
        {"terminal_id": "T-BAD-06", "project_id": "RADIO", "instance_id": "recv-west-02",
         "logical_ts": t * 1000, "firmware": "2.1.1", "code": 200,
         "rtt_us": -500, "timed_out": False},
        # 7 时延非数值
        {"tid": "T-BAD-07", "proj": "MOISTURE", "svc": "recv-central-05",
         "ts": to_iso_cst(t), "fw_ver": "3.0.1", "status": "OK",
         "delay_ms": "soon", "timeout_flag": "N"},
        # 8 固件版本格式非法
        {"terminal_sn": "T-BAD-08", "item_code": "REBOUND", "service_id": "recv-east-01",
         "probe_time": t, "fw_version": "firmware-x", "resp_code": 200,
         "latency_ms": 11.0, "timeout": 0},
        # 9 时刻字符串无法解析（v2 毫秒字段里塞了非法文本）
        {"terminal_id": "T-BAD-09", "project_id": "RADIO", "instance_id": "recv-north-03",
         "logical_ts": "not-a-time", "firmware": "2.1.2", "code": 200,
         "rtt_us": 2000, "timed_out": False},
        # 10 服务实例标识缺失
        {"terminal_sn": "T-BAD-10", "item_code": "MOISTURE",
         "probe_time": t, "fw_version": "1.2.4", "resp_code": 200,
         "latency_ms": 9.0, "timeout": 0},
    ]


def generate_sample(seed: int = SEED_DEFAULT) -> dict[str, Any]:
    """生成完整样本集（确定性）。"""
    rng = random.Random(seed)
    batches: list[dict[str, Any]] = []
    event_keys: list[tuple[str, int]] = []

    for inst_index, (instance_id, kind, name, start_offset, terminal_pool) in enumerate(INSTANCES):
        records: list[dict[str, Any]] = []
        profile = PROFILES[instance_id]
        for tick in range(N_TICKS):
            logical_time = BASE_TIME + tick * TICK_SECONDS
            key = (instance_id, tick)
            event_keys.append(key)
            terminal_id = rng.choice(terminal_pool)
            project_id = TERMINAL_PROJECT[terminal_id]
            script = CONFLICT_SCRIPT.get(key)

            if script and "primary_family" in script:
                family = script["primary_family"]
                firmware = script["primary_fw"]
            else:
                family = ["v1", "v2", "v3"][(tick + inst_index) % 3]
                firmware = _firmware_patch(family, rng)

            code, is_timeout, latency_ms = _outcome_spec(profile[tick], rng)
            primary = render_raw(
                family, terminal_id=terminal_id, project_id=project_id,
                instance_id=instance_id, logical_time=logical_time,
                firmware=firmware, code=code, is_timeout=is_timeout,
                latency_ms=latency_ms, rng=rng,
            )
            records.append(primary)

            if script and script["kind"] == "exact_duplicate":
                records.append(dict(primary))

            if script and script.get("extra_family"):
                extra_key = script["extra_key"]
                e_code, e_tmo, e_lat = _outcome_spec(extra_key, rng)
                extra_terminal = script.get("extra_terminal", terminal_id)
                extra_project = TERMINAL_PROJECT.get(extra_terminal, project_id)
                records.append(render_raw(
                    script["extra_family"], terminal_id=extra_terminal,
                    project_id=extra_project, instance_id=instance_id,
                    logical_time=logical_time, firmware=script["extra_fw"],
                    code=e_code, is_timeout=e_tmo, latency_ms=e_lat, rng=rng,
                ))

            # 种子驱动的断网补传：同工况、换方言重发（规范结果一致）
            if key not in CONFLICT_SCRIPT and rng.random() < 0.035:
                re_family = rng.choice(["v1", "v2", "v3"])
                re_fw = _firmware_patch(re_family, rng)
                re_tid = rng.choice(terminal_pool)
                re_project = TERMINAL_PROJECT[re_tid]
                re_code, re_tmo, re_lat = _outcome_spec(profile[tick], rng)
                records.append(render_raw(
                    re_family, terminal_id=re_tid, project_id=re_project,
                    instance_id=instance_id, logical_time=logical_time,
                    firmware=re_fw, code=re_code, is_timeout=re_tmo,
                    latency_ms=re_lat, rng=rng,
                ))

        batches.append({
            "batch_id": f"BATCH-{instance_id}",
            "source": f"{kind}-probe-stream",
            "record_count": len(records),
            "records": records,
        })

    bad_records = _malformed_batch()
    batches.append({
        "batch_id": "BATCH-MALFORMED",
        "source": "terminal-validation-edge-cases",
        "record_count": len(bad_records),
        "records": bad_records,
    })

    terminals = [dict(t) for t in TERMINALS]
    instances = [
        {
            "instance_id": iid,
            "kind": kind,
            "name": name,
            "start_time": (BASE_TIME + off) if off is not None else None,
            "start_iso": to_iso_cst(BASE_TIME + off) if off is not None else None,
            "terminal_pool": pool,
        }
        for iid, kind, name, off, pool in INSTANCES
    ]
    requests = [
        {
            "request_id": rid,
            "submit_time": to_iso_cst(BASE_TIME + offset),
            "target_instance": target,
            "project_id": project,
            "packages": packages,
            "note": "断网恢复后集中补传的资料交接请求",
        }
        for rid, target, offset, project, packages in REQUEST_SCRIPT
    ]

    return {
        "seed": seed,
        "base_time": BASE_TIME,
        "base_iso": to_iso_cst(BASE_TIME),
        "tick_seconds": TICK_SECONDS,
        "n_ticks": N_TICKS,
        "change_time": CHANGE_TIME,
        "gate_eval_time": GATE_EVAL_TIME,
        "terminals": terminals,
        "instances": instances,
        "batches": batches,
        "dependencies": DEPENDENCIES,
        "requests": requests,
        "meta": {
            "generator": "station_core.generator.generate_sample",
            "description": "固定种子建材再利用检测站交接门禁样本",
        },
    }


def iter_raw_rows(sample: dict[str, Any]):
    """按批次顺序产出 ``(batch_id, 全局行号(1-based), 批次内行号, raw)``。"""
    global_row = 0
    for batch in sample["batches"]:
        for local_row, raw in enumerate(batch["records"], start=1):
            global_row += 1
            yield batch["batch_id"], global_row, local_row, raw
