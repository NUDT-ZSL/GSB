"""统一作业—节点—存储卷数据模型与单位换算。"""
from __future__ import annotations

from dataclasses import dataclass, field

MILLICORES_PER_CORE = 1000

PRIORITY_CLASS = {
    "critical": 5,
    "high": 4,
    "medium": 3,
    "low": 2,
    "minimal": 1,
}


def parse_cpu_millicores(value) -> int:
    """把各版本 CPU 写法统一换算为毫核（int）。

    支持：数值核数（2 / 2.5）、"2.5" 字符串、"2500m" 毫核字符串。
    """
    if isinstance(value, bool):
        raise ValueError(f"非法 CPU 取值: {value!r}")
    if isinstance(value, (int, float)):
        return int(round(float(value) * MILLICORES_PER_CORE))
    text = str(value).strip()
    if text.endswith("m"):
        return int(text[:-1])
    return int(round(float(text) * MILLICORES_PER_CORE))


_MEM_SCALE_MIB = {
    "Ki": 1.0 / 1024.0,
    "Mi": 1.0,
    "Gi": 1024.0,
    "Ti": 1024.0 * 1024.0,
    "K": 1e3 / 2**20,
    "M": 1e6 / 2**20,
    "G": 1e9 / 2**20,
}


def parse_memory_mib(value) -> int:
    """把各版本内存写法统一换算为 MiB（int）。

    支持：数值（视为 MiB）、"6144Mi"、"6Gi"、"512M" 等后缀写法。
    """
    if isinstance(value, bool):
        raise ValueError(f"非法内存取值: {value!r}")
    if isinstance(value, (int, float)):
        return int(round(float(value)))
    text = str(value).strip()
    for suffix, scale in sorted(_MEM_SCALE_MIB.items(), key=lambda kv: -len(kv[0])):
        if text.endswith(suffix):
            return int(round(float(text[: -len(suffix)]) * scale))
    return int(round(float(text)))


def parse_priority(value) -> int:
    """统一优先级口径：整数 1-5，数值越大越优先。"""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = str(value).strip()
    if text in PRIORITY_CLASS:
        return PRIORITY_CLASS[text]
    return int(text)


@dataclass(frozen=True)
class Source:
    """字段级来源溯源：schema 版本 + 源文件路径 + 源文件行号（1 起）。"""

    version: str
    path: str
    line: int


@dataclass
class Job:
    job_id: str
    shard_id: str
    season: str
    ra_min: float
    ra_max: float
    dec_min: float
    dec_max: float
    size_gb: float
    cpu_mc: int
    mem_mib: int
    priority: int
    volumes: tuple
    submit_tick: int
    duration: int
    index: int  # 作业清单原始次序
    provenance: dict = field(default_factory=dict)  # field name -> Source

    @property
    def queue_key(self):
        """排队序键：优先级降序、提交逻辑时刻升序、清单原始次序升序。"""
        return (-self.priority, self.submit_tick, self.index)

    @property
    def sky_key(self) -> str:
        return (
            f"RA[{self.ra_min:g},{self.ra_max:g}]"
            f" DEC[{self.dec_min:g},{self.dec_max:g}]"
        )


@dataclass
class Node:
    name: str
    cores_mc: int
    mem_mib: int
    labels: dict
    volumes: tuple  # 可挂载存储卷名


@dataclass
class Volume:
    name: str
    gateway: str
    max_attachments: int
