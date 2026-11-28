"""公共常量、数据结构与纯函数工具。"""

from __future__ import annotations

from dataclasses import dataclass
RESOURCE_TYPES = ("cpu", "io", "mem", "net")


class BusinessError(Exception):
    """工程声明级致命错误，携带 E_ 前缀业务码与退出码。"""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code

    def to_entry(self) -> dict:
        return {"code": self.code, "message": self.message}


# 工程声明校验类业务码（致命，退出码 2）
E_WINDOW_INVALID = "E_WINDOW_INVALID"
E_DOWNSAMPLE_INVALID = "E_DOWNSAMPLE_INVALID"
E_METRIC_NON_INTEGER = "E_METRIC_NON_INTEGER"
E_EVENT_INVALID = "E_EVENT_INVALID"
E_MISSING_FIELD = "E_MISSING_FIELD"
E_RESOURCE_UNKNOWN = "E_RESOURCE_UNKNOWN"

# 阶段事件类业务码（异常可继续剖析，退出码 0，结构化输出标注）
E_ORPHAN_STAGE = "E_ORPHAN_STAGE"
E_CROSS_JOB_PARENT = "E_CROSS_JOB_PARENT"
E_NEGATIVE_DURATION = "E_NEGATIVE_DURATION"


@dataclass(frozen=True)
class Stage:
    """一个作业内的一个调用阶段。"""

    job_id: str
    stage_id: str
    parent_stage_id: str | None
    node_id: str
    group_id: str
    start: int
    end: int

    @property
    def key(self) -> str:
        return f"{self.job_id}/{self.stage_id}"

    @property
    def duration(self) -> int:
        return self.end - self.start

    @property
    def is_valid_interval(self) -> bool:
        return self.end >= self.start


@dataclass(frozen=True)
class Sample:
    """某节点某逻辑时刻的一条整型资源采样。"""

    node_id: str
    t: int
    values: dict


@dataclass
class AlignParams:
    window_width: int
    downsample_step: int = 1


def byte_key(text: str) -> bytes:
    """阶段/资源/节点标识的字节序键。"""
    return str(text).encode("utf-8")


def permille(numerator: int, denominator: int) -> int:
    """千分比整数（四舍五入，半数向上），分母为 0 时返回 0。"""
    if denominator <= 0:
        return 0
    quotient, remainder = divmod(numerator * 1000, denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient


def is_plain_int(value) -> bool:
    """严格整型校验：布尔值不算整数。"""
    return isinstance(value, int) and not isinstance(value, bool)


def require_int(value, field_name: str, code: str = E_METRIC_NON_INTEGER):
    if not is_plain_int(value):
        raise BusinessError(code, f"字段 {field_name} 必须是整数，实际类型为 {type(value).__name__}")
    return value


class DeterministicRng:
    """固定整数种子的确定性 LCG 随机源（Numerical Recipes 参数）。"""

    _MOD = 1 << 32
    _MUL = 1664525
    _INC = 1013904223

    def __init__(self, seed: int):
        if not is_plain_int(seed):
            raise BusinessError(E_METRIC_NON_INTEGER, "随机种子必须是整数")
        self._state = seed & (self._MOD - 1)

    def next_uint(self) -> int:
        self._state = (self._MUL * self._state + self._INC) % self._MOD
        return self._state

    def next_int(self, low: int, high: int) -> int:
        """返回闭区间 [low, high] 内的确定性整数。"""
        if high < low:
            raise ValueError("上界必须不小于下界")
        span = high - low + 1
        return low + self.next_uint() % span


def dump_json(payload: dict) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
