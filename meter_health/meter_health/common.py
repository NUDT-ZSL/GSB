"""公共常量、数据状态与确定性工具函数。

逻辑时间使用整数 tick（逻辑时刻），所有比值均以整数千分比（permille）表示，
保证同一输入在任何机器、任何时间重复运行都得到逐字节一致的结果。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

# ---- 数据状态（上报记录的 data_status 取值）----
SUCCESS = "SUCCESS"        # 成功
TIMEOUT = "TIMEOUT"        # 终端超时
CHECKSUM = "CHECKSUM_ERR"  # 规约校验错
NULL = "NULL"              # 空值
ABSENT = "ABSENT"          # 该周期无任何上报记录（归一化时补出）

DATA_STATUSES = (SUCCESS, TIMEOUT, CHECKSUM, NULL)
UNSUCCESSFUL_STATUSES = (TIMEOUT, CHECKSUM, NULL, ABSENT)

# ---- 健康分级 ----
GRADE_NORMAL = "NORMAL"    # 正常
GRADE_DEGRADED = "DEGRADED"  # 降级
GRADE_INTERRUPTED = "INTERRUPTED"  # 中断

# ---- 采集链路环节与依赖边 ----
SEG_TERMINAL = "TERMINAL"            # 终端
SEG_CONCENTRATOR = "CONCENTRATOR"    # 集中器
SEG_MASTER_CHANNEL = "MASTER_CHANNEL"  # 主站通道
SEGMENTS = (SEG_TERMINAL, SEG_CONCENTRATOR, SEG_MASTER_CHANNEL)

# 依赖边：segment -> upstream（数据流向 master；上游不健康会连带下游不可达）
DEFAULT_EDGES = (
    {"segment": SEG_CONCENTRATOR, "upstream": SEG_MASTER_CHANNEL},
    {"segment": SEG_TERMINAL, "upstream": SEG_CONCENTRATOR},
)

# ---- 处置策略 ----
ACTION_RECALL = "RECALL"      # 补采
ACTION_BYPASS = "BYPASS"      # 旁路
ACTION_DEGRADE = "DEGRADE"    # 降级
ACTIONS = (ACTION_RECALL, ACTION_BYPASS, ACTION_DEGRADE)

# ---- 结构化异常类型 ----
ANOM_DUP_METER = "DUPLICATE_METER_ID"          # 计量点标识重复
ANOM_OFF_SLOT = "RECORD_OFF_SLOT"              # 上报时刻不落在声明周期内
ANOM_PROTOCOL = "PROTOCOL_TERMINAL_CONFLICT"   # 规约与终端声明冲突
ANOM_DANGLING = "DANGLING_TASK_METER_REF"      # 任务计量点集合引用悬空
ANOM_UNKNOWN_MP = "UNKNOWN_METER_RECORD"       # 上报记录引用了台账不存在的计量点
ANOM_DUP_SLOT = "DUPLICATE_SLOT_RECORD"        # 同一周期出现多条上报记录


def permille(numerator: int, denominator: int) -> int:
    """整数千分比，四舍五入（非负整数）。"""
    if denominator <= 0:
        return 0
    return (numerator * 1000 + denominator // 2) // denominator


def largest_remainder(weights: Iterable[int], total: int = 1000) -> list[int]:
    """按权重把 total 拆成整数（最大余数法），保证和为 total 且每项 >=1。

    用于多候选归因时把置信度归一到千分比，结果确定且可复算。
    """
    weights = [max(0, int(w)) for w in weights]
    n = len(weights)
    if n == 0:
        return []
    weight_sum = sum(weights)
    if weight_sum == 0:
        weights = [1] * n
        weight_sum = n
    raw = [total * w / weight_sum for w in weights]
    floors = [int(x) for x in raw]
    short = total - sum(floors)
    # 余数大的优先补 1；余数相同按权重再按原始下标，保证确定性
    order = sorted(range(n), key=lambda i: (-(raw[i] - floors[i]), -weights[i], i))
    result = floors[:]
    for idx in order:
        if short <= 0:
            break
        result[idx] += 1
        short -= 1
    # 极端情况下保证每项至少为 1
    for i in range(n):
        if result[i] == 0 and short > 0:
            result[i] = 1
            short -= 1
    return result


def stable_dumps(obj: Any) -> str:
    """键排序、无尾空格的确定性 JSON 文本。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stable_hash(obj: Any) -> str:
    """对任意可 JSON 化对象计算稳定的短哈希，用于版本标识。"""
    return hashlib.sha256(stable_dumps(obj).encode("utf-8")).hexdigest()[:16]


def write_json(path: str, obj: Any) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                _stringify_keys(obj), ensure_ascii=False, indent=2, sort_keys=True
            )
        )
        fh.write("\n")


def _stringify_keys(obj: Any) -> Any:
    """递归把字典的非字符串键转为字符串，保证 sort_keys 可比较且 JSON 合法。"""
    if isinstance(obj, dict):
        return {
            str(key): _stringify_keys(value) for key, value in sorted(obj.items(), key=lambda item: str(item[0]))
        }
    if isinstance(obj, (list, tuple)):
        return [_stringify_keys(item) for item in obj]
    return obj


def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
