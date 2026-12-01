"""领域常量、归一化表示与确定性工具。

时间语义
--------
所有时间均为整数逻辑时刻 ``tick``；所有区间采用半开区间 ``[start, end)``，
因此“恰好在 ``end`` 时刻完成”视为合法（``finish <= end``），
“窗口关闭后 1 个 tick 才完成”视为越界。

缺失原因三分类（业务要求 5）
-----------------------------
``CAPABILITY_MISSING`` 能力缺失：没有任何可达边缘站具备所需编解码/采样转换能力。
``CAPACITY_INSUFFICIENT`` 容量不足：站点暂存空间（含累计预留）或终端电量不够。
``WINDOW_EXPIRED`` 窗口过期：链路窗口放不下传输，或转码完成晚于声明截止时刻。
"""
from __future__ import annotations

import re
from typing import Any, Optional

SCHEMA_VERSION = "1.0"

R_CAPABILITY = "CAPABILITY_MISSING"
R_CAPACITY = "CAPACITY_INSUFFICIENT"
R_WINDOW = "WINDOW_EXPIRED"

REASON_CLASS_LABELS = {
    R_CAPABILITY: "能力缺失：没有站点具备所需编解码/采样转换能力",
    R_CAPACITY: "容量不足：边缘站暂存空间或终端电量约束无法满足",
    R_WINDOW: "窗口过期：链路窗口或完成截止时刻内无法完成",
}

PRIMARY_PRECEDENCE = (R_CAPABILITY, R_CAPACITY, R_WINDOW)

# 规范格式注册表：canonical id -> 元数据。别名在 canon_format 中归一。
FORMAT_REGISTRY: dict[str, dict[str, Any]] = {
    "JPEG": {"kind": "image", "label": "JPEG 照片", "default_bits": 8},
    "PNG": {"kind": "image", "label": "PNG 图像", "default_bits": 8},
    "HEIC": {"kind": "image", "label": "HEIC 照片", "default_bits": 12},
    "RAW": {"kind": "image", "label": "RAW 原始照片", "default_bits": 14},
    "H264": {"kind": "video", "label": "H.264 视频", "default_bits": None},
    "H265": {"kind": "video", "label": "H.265/HEVC 视频", "default_bits": None},
    "GPX": {"kind": "track", "label": "GPX 轨迹", "default_bits": None},
    "CSV": {"kind": "measurement", "label": "CSV 测量记录", "default_bits": None},
    "PCM_S16": {"kind": "audio", "label": "PCM 16bit 音频", "default_bits": 16, "default_rate": 44100},
    "PCM_S24": {"kind": "audio", "label": "PCM 24bit 音频", "default_bits": 24, "default_rate": 48000},
}

_ALIAS_RAW: dict[str, str] = {}

# 显式别名（分隔符归一后也会再匹配一次）。
_EXTRA_ALIASES = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "imagejpeg": "JPEG",
    "imagejpg": "JPEG",
    "png": "PNG",
    "imagepng": "PNG",
    "heic": "HEIC",
    "heif": "HEIC",
    "imageheic": "HEIC",
    "imageheif": "HEIC",
    "raw": "RAW",
    "dng": "RAW",
    "imagedng": "RAW",
    "h264": "H264",
    "avc": "H264",
    "videoh264": "H264",
    "mpeg4avc": "H264",
    "h265": "H265",
    "hevc": "H265",
    "videoh265": "H265",
    "gpx": "GPX",
    "applicationgpxxml": "GPX",
    "csv": "CSV",
    "textcsv": "CSV",
    "pcms16le": "PCM_S16",
    "s16le": "PCM_S16",
    "pcm16": "PCM_S16",
    "wav16": "PCM_S16",
    "pcms16": "PCM_S16",
    "pcms24le": "PCM_S24",
    "s24le": "PCM_S24",
    "pcm24": "PCM_S24",
    "wav24": "PCM_S24",
    "pcms24": "PCM_S24",
}
_ALIAS_RAW.update(_EXTRA_ALIASES)

_SEP_RE = re.compile(r"[\s_\-/\.]+")


def canon_format(token: Any) -> str:
    """把任意格式别名归一为规范 ID；未知格式保留为 ``CUSTOM:<归一化串>``。"""
    if token is None:
        return "UNKNOWN"
    raw = str(token).strip()
    if not raw:
        return "UNKNOWN"
    low = raw.lower()
    if low in _ALIAS_RAW:
        return _ALIAS_RAW[low]
    compact = _SEP_RE.sub("", low)
    if compact in _ALIAS_RAW:
        return _ALIAS_RAW[compact]
    for alias, canon in _ALIAS_RAW.items():
        if _SEP_RE.sub("", alias) == compact:
            return canon
    return f"CUSTOM:{compact.upper()}"


def format_label(canon: str) -> str:
    meta = FORMAT_REGISTRY.get(canon)
    return meta["label"] if meta else canon


def opt_int(value: Any) -> Optional[int]:
    """把声明里的数值归一为 int；None/空串返回 None；非法值抛 ValueError。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    if text == "":
        return None
    return int(text)


def require_int(value: Any, field: str) -> int:
    result = opt_int(value)
    if result is None:
        raise ValueError(f"字段 {field} 必须是整数，实际为 {value!r}")
    return result


def ceil_div(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise ValueError("分母必须为正整数")
    return (numerator + denominator - 1) // denominator


def transfer_ticks(size: int, link_rate: int) -> int:
    """按链路速率（每 tick 可传的存储单位数）计算传输所需 tick（向上取整）。"""
    return ceil_div(int(size), int(link_rate))


def conv_spec_tuple(fmt: str, bits: Any, rate: Any) -> tuple[str, Optional[int], Optional[int]]:
    return (canon_format(fmt), opt_int(bits), opt_int(rate))


def package_conversion_tuple(pkg: dict[str, Any]) -> tuple[str, Optional[int], Optional[int], str, Optional[int], Optional[int]]:
    """作业包声明的 (源格式, 源精度, 源采样率, 目标格式, 目标精度, 目标采样率)。

    目标精度/采样率缺省时视为与源相同（即不要求精度/采样率转换）。
    """
    src_fmt = canon_format(pkg.get("source_format"))
    src_bits = opt_int(pkg.get("source_sample_bits", pkg.get("sample_bits")))
    src_rate = opt_int(pkg.get("source_sample_rate"))
    dst_fmt = canon_format(pkg.get("target_format") or pkg.get("source_format"))
    dst_bits = opt_int(pkg.get("target_sample_bits"))
    dst_rate = opt_int(pkg.get("target_sample_rate"))
    if dst_bits is None:
        dst_bits = src_bits
    if dst_rate is None:
        dst_rate = src_rate
    return (src_fmt, src_bits, src_rate, dst_fmt, dst_bits, dst_rate)


def rule_conversion_tuple(rule: dict[str, Any]) -> tuple[str, Optional[int], Optional[int], str, Optional[int], Optional[int]]:
    """台账转码规则归一为同样的六元组。"""
    return (
        canon_format(rule.get("from_format", rule.get("from"))),
        opt_int(rule.get("from_sample_bits", rule.get("from_bits"))),
        opt_int(rule.get("from_sample_rate", rule.get("from_rate"))),
        canon_format(rule.get("to_format", rule.get("to"))),
        opt_int(rule.get("to_sample_bits", rule.get("to_bits"))),
        opt_int(rule.get("to_sample_rate", rule.get("to_rate"))),
    )


def conv_key(tup: tuple[Any, ...]) -> str:
    fmt_s, bits_s, rate_s, fmt_d, bits_d, rate_d = tup
    return f"{fmt_s}|{bits_s if bits_s is not None else '-'}@{rate_s if rate_s is not None else '-'}>{fmt_d}|{bits_d if bits_d is not None else '-'}@{rate_d if rate_d is not None else '-'}"


def requires_conversion(pkg: dict[str, Any]) -> bool:
    tup = package_conversion_tuple(pkg)
    return tup[0] != tup[3] or tup[1] != tup[4] or tup[2] != tup[5]


def service_contains(service_windows: list[list[int]], start: int, end: int) -> bool:
    """区间 [start,end) 是否完整落在某个可服务时段内。"""
    for window in service_windows or []:
        ws, we = int(window[0]), int(window[1])
        if ws <= start and end <= we:
            return True
    return False


def earliest_service_slot(floor: int, duration: int, service_windows: list[list[int]]) -> Optional[int]:
    """在可服务时段内，从 ``floor`` 起找最早能放下长度 ``duration`` 的连续区间起点。"""
    if duration <= 0:
        return floor
    cur = int(floor)
    for window in sorted(([int(w[0]), int(w[1])] for w in (service_windows or [])), key=lambda w: (w[0], w[1])):
        ws, we = window
        if cur < ws:
            cur = ws
        if cur + duration <= we:
            return cur
        if cur < we:
            cur = we
    return None


class DeterministicRng:
    """mulberry32 确定性伪随机数发生器：不依赖全局随机状态，跨目录/重复运行稳定。"""

    def __init__(self, seed: int):
        self.state = int(seed) & 0xFFFFFFFF

    def u32(self) -> int:
        self.state = (self.state + 0x6D2B79F5) & 0xFFFFFFFF
        t = self.state
        t = (t ^ (t >> 15)) * (t | 1) & 0xFFFFFFFF
        t ^= t + ((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF
        return (t ^ (t >> 14)) & 0xFFFFFFFF

    def randint(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError("randint 区间为空")
        return low + self.u32() % (high - low + 1)

    def choice(self, items: list[Any]) -> Any:
        return items[self.u32() % len(items)]

    def shuffle(self, items: list[Any]) -> list[Any]:
        result = list(items)
        for i in range(len(result) - 1, 0, -1):
            j = self.u32() % (i + 1)
            result[i], result[j] = result[j], result[i]
        return result
