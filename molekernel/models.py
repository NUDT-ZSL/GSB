"""内核共享数据结构与稳定的错误码/路由类别常量。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# 清单解析阶段错误码
E_META = "E_META"  # 元数据自身不合法：版本号、分片连续性、维度、配置分片数等
E_REF = "E_REF"  # 引用无法解析：谱系父版本、特征映射表、分片文件缺失

# 完整性阶段不符类型（写入 corrupt_shards 的 mismatch_type 字段）
HASH_MISMATCH = "HASH_MISMATCH"
SIZE_MISMATCH = "SIZE_MISMATCH"
SHAPE_MISMATCH = "SHAPE_MISMATCH"
FILE_MISSING = "FILE_MISSING"

# 路由依据类别
ROUTE_DIRECT = "DIRECT"  # 目标版本可加载、已就绪且驻留
ROUTE_FALLBACK = "FALLBACK"  # 目标不可用，沿谱系降级到祖先版本
ROUTE_WAIT = "WAIT"  # 目标仅未就绪，且没有可降级祖先，等待新版本就绪
ROUTE_UNSERVICEABLE = "UNSERVICEABLE"  # 谱系链无任何可用版本

# 路由结论（selected_version 之外的稳定状态值）
STATE_WAIT = "WAIT"
STATE_UNSERVICEABLE = "UNSERVICEABLE"


@dataclass
class Issue:
    """解析期问题条目，始终带版本号与稳定错误码。"""

    version: str
    code: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CorruptShard:
    """损坏/不符分片条目，保留声明值与实测值以便复盘。"""

    version: str
    shard_index: int
    mismatch_type: str
    declared: Any
    observed: Any

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FallbackDecision:
    """单次回退裁决与完整父版本链。"""

    request_id: str
    rejected_version: str
    reject_reasons: list[str]
    chain: list[str]
    selected_version: str
    basis: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RouteRecord:
    """逐请求路由表条目。"""

    seq: int
    request_id: str
    molecule_batch_id: str
    declared_version: str
    selected_version: str
    route_basis: str
    reason: str
    fallback_chain: list[str] = field(default_factory=list)
    recorded_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
