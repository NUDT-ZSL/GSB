"""资源单位解析与精确换算。

全部数值使用 :class:`decimal.Decimal` 运算并按 ``ROUND_HALF_UP`` 取整，
内部统一模型为：cpu -> 毫核（millicores），memory / ephemeral-storage -> MiB。
"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation


class UnitError(ValueError):
    """无法识别的资源单位。"""


class InvalidQuantityError(ValueError):
    """请求值非法（无法解析为数字、为空或为负）。"""


# CPU：纯数字（核）或 m 结尾（毫核）
CPU_PATTERN = re.compile(r"^(?P<number>\d+(?:\.\d+)?)(?P<suffix>m?)$")

# 内存 / 临时存储：十进制（K/M/G/T）与二进制（Ki/Mi/Gi/Ti）两种词法
MEMORY_PATTERN = re.compile(
    r"^(?P<number>\d+(?:\.\d+)?)(?P<suffix>Ki|Mi|Gi|Ti|Pi|Ei|k|K|M|G|T|P|E)?$"
)

# 各后缀换算到字节的精确比例（10 的幂或 2 的幂）
MEMORY_TO_BYTES: dict[str, Decimal] = {
    "k": Decimal(1000),
    "K": Decimal(1000),
    "M": Decimal(1000) ** 2,
    "G": Decimal(1000) ** 3,
    "T": Decimal(1000) ** 4,
    "P": Decimal(1000) ** 5,
    "E": Decimal(1000) ** 6,
    "Ki": Decimal(1024),
    "Mi": Decimal(1024) ** 2,
    "Gi": Decimal(1024) ** 3,
    "Ti": Decimal(1024) ** 4,
    "Pi": Decimal(1024) ** 5,
    "Ei": Decimal(1024) ** 6,
}

BYTES_PER_MIB = Decimal(1024) ** 2


def _split_quantity(value: object, pattern: re.Pattern[str], kind: str) -> tuple[Decimal, str]:
    """把资源量切分为精确数字与后缀，并做基础合法性校验。"""
    if value is None:
        raise InvalidQuantityError(f"{kind} 请求值为空")
    if isinstance(value, bool):
        raise InvalidQuantityError(f"{kind} 请求值不允许使用布尔量: {value!r}")
    if isinstance(value, (int, Decimal)):
        text = str(value)
    elif isinstance(value, float):
        text = format(Decimal(str(value)), "f")
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise InvalidQuantityError(f"{kind} 请求值类型非法: {type(value).__name__}")

    if not text:
        raise InvalidQuantityError(f"{kind} 请求值为空字符串")

    match = pattern.match(text)
    if not match:
        # 形如 500u、2.3.1、abc：数字可解析但后缀不在词法内 -> 单位错误；
        # 完全没有数字形态 -> 非法值。
        numeric_prefix = re.match(r"^(\d+(?:\.\d+)?)", text)
        if numeric_prefix:
            raise UnitError(f"{kind} 单位无法识别: {text!r}")
        raise InvalidQuantityError(f"{kind} 请求值非法: {text!r}")

    number_text = match.group("number")
    suffix = match.group("suffix") or ""
    try:
        number = Decimal(number_text)
    except InvalidOperation as exc:
        raise InvalidQuantityError(f"{kind} 请求值非法: {text!r}") from exc

    if number < 0:
        raise InvalidQuantityError(f"{kind} 请求值不允许为负: {text!r}")
    return number, suffix


def parse_cpu(value: object) -> int:
    """把 CPU 请求精确换算为毫核整数。"""
    number, suffix = _split_quantity(value, CPU_PATTERN, "cpu")
    if suffix == "m":
        millicores = number
    elif suffix == "":
        millicores = number * Decimal(1000)
    else:  # 正则已限制，仅作防御
        raise UnitError(f"cpu 单位无法识别: {value!r}")
    return int(millicores.to_integral_value(rounding=ROUND_HALF_UP))


def parse_memory(value: object) -> int:
    """把内存 / 临时存储请求精确换算为 MiB 整数。"""
    number, suffix = _split_quantity(value, MEMORY_PATTERN, "memory")
    if suffix == "":
        bytes_value = number
    else:
        factor = MEMORY_TO_BYTES.get(suffix)
        if factor is None:
            raise UnitError(f"内存单位无法识别: {value!r}")
        bytes_value = number * factor
    mib = bytes_value / BYTES_PER_MIB
    return int(mib.to_integral_value(rounding=ROUND_HALF_UP))


def parse_quantity(resource: str, value: object) -> int:
    """按资源维度选择换算器。"""
    if resource == "cpu":
        return parse_cpu(value)
    if resource in ("memory", "ephemeral_storage"):
        return parse_memory(value)
    raise KeyError(f"未知资源维度: {resource}")


RESOURCE_ORDER = ("cpu", "memory", "ephemeral_storage")

# 维度 -> 清单里的键名
MANIFEST_KEY = {
    "cpu": "cpu",
    "memory": "memory",
    "ephemeral_storage": "ephemeral-storage",
}

# 维度 -> 内部模型单位
INTERNAL_UNIT = {
    "cpu": "millicores",
    "memory": "MiB",
    "ephemeral_storage": "MiB",
}
