"""统一观测模型、响应码归一化与健康等级常量。"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Dict, Optional


# 健康三档，rank 越大越健康；门禁等级比较使用 rank。
GRADE_HEALTHY = "healthy"
GRADE_DEGRADED = "degraded"
GRADE_UNHEALTHY = "unhealthy"

GRADE_RANK: Dict[str, int] = {
    GRADE_HEALTHY: 2,
    GRADE_DEGRADED: 1,
    GRADE_UNHEALTHY: 0,
}

GRADE_LABEL_CN: Dict[str, str] = {
    GRADE_HEALTHY: "健康",
    GRADE_DEGRADED: "降级",
    GRADE_UNHEALTHY: "不健康",
}


RESULT_SUCCESS = "success"
RESULT_FAILURE = "failure"
RESULT_TIMEOUT = "timeout"


# 规范响应码 -> 严重度（越大越严重，用于同刻冲突裁决）。
CODE_SEVERITY: Dict[int, int] = {
    200: 0,
    400: 2,
    401: 2,
    403: 2,
    404: 2,
    409: 2,
    429: 2,
    500: 3,
    502: 3,
    503: 3,
    504: 4,
}

# 各固件版本里响应码的不同写法 -> 规范 HTTP 风格码。
CODE_ALIASES: Dict[str, int] = {
    "200": 200, "0": 200, "ok": 200, "success": 200, "successful": 200,
    "正常": 200,
    "400": 400, "bad_request": 400,
    "401": 401, "unauthorized": 401,
    "403": 403, "forbidden": 403,
    "404": 404, "not_found": 404,
    "409": 409, "conflict": 409,
    "429": 429, "too_many_requests": 429, "rate_limited": 429,
    "500": 500, "internal_error": 500, "error": 500, "fail": 500,
    "failed": 500, "failure": 500, "err_500": 500,
    "502": 502, "bad_gateway": 502,
    "503": 503, "unavailable": 503, "service_unavailable": 503,
    "err_503": 503,
    "504": 504, "timeout": 504, "timed_out": 504, "gateway_timeout": 504,
    "timedout": 504,
}


class CodeParseError(ValueError):
    pass


def normalize_response_code(raw: Any) -> int:
    """把异构响应码归一为规范整数码；无法识别则抛 CodeParseError。"""
    if raw is None or raw == "":
        raise CodeParseError("响应码为空")
    if isinstance(raw, bool):
        raise CodeParseError(f"非法响应码: {raw!r}")
    if isinstance(raw, int):
        code = raw
    elif isinstance(raw, float) and raw.is_integer():
        code = int(raw)
    else:
        text = str(raw).strip().lower()
        if text in CODE_ALIASES:
            return CODE_ALIASES[text]
        try:
            code = int(text)
        except ValueError as exc:
            raise CodeParseError(f"无法识别的响应码: {raw!r}") from exc
    if code not in CODE_SEVERITY:
        raise CodeParseError(f"未知响应码: {code}")
    return code


def result_of_code(code: int, is_timeout: bool) -> str:
    if is_timeout or code == 504:
        return RESULT_TIMEOUT
    if code == 200:
        return RESULT_SUCCESS
    return RESULT_FAILURE


def parse_firmware_version(raw: Any) -> tuple[int, int, int]:
    """解析 ``1.2.7`` / ``v3.0.1`` 形式的固件版本为可比较元组。"""
    if raw is None:
        raise ValueError("固件版本为空")
    text = str(raw).strip()
    if not text:
        raise ValueError("固件版本为空字符串")
    cleaned = text
    if cleaned[:1].lower() == "v":
        cleaned = cleaned[1:]
    parts = cleaned.split(".")
    nums: list[int] = []
    for part in parts:
        digits = ""
        for ch in part:
            if ch.isdigit():
                digits += ch
            else:
                break
        if digits == "":
            raise ValueError(f"无法解析固件版本: {raw!r}")
        nums.append(int(digits))
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def parse_timeout_flag(raw: Any) -> Optional[bool]:
    """解析各版本超时标记；字段缺失返回 None（交由响应码推断）。"""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        if raw in (0, 1):
            return bool(raw)
        raise ValueError(f"非法超时标记: {raw!r}")
    text = str(raw).strip().lower()
    if text in ("", "none", "null"):
        return None
    if text in ("1", "true", "t", "yes", "y", "timeout", "timed_out", "timeout_flag", "是", "超时"):
        return True
    if text in ("0", "false", "f", "no", "n", "ok", "normal", "否", "正常"):
        return False
    raise ValueError(f"无法识别的超时标记: {raw!r}")


@dataclass
class Observation:
    """归一化后的统一探测观测模型。"""
    uid: str
    row_no: int
    batch_id: str
    terminal_id: str
    project_id: str
    instance_id: str
    logical_time: int
    firmware: str
    fw_tuple: tuple[int, int, int]
    response_code: int
    code_severity: int
    latency_ms: float
    is_timeout: bool
    result: str
    source_firmware_family: str

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["fw_tuple"] = list(self.fw_tuple)
        return data


@dataclass
class NormalizationError:
    row_no: int
    batch_id: str
    terminal_id: str
    project_id: str
    instance_id: str
    firmware: str
    reasons: list[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
