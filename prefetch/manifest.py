"""分片清单与存储卷声明解析、映射表构建与可调度性判定。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .config import load_json


@dataclass(frozen=True)
class VolumeDecl:
    volume_id: str
    name: str
    role: str
    access_latency: int
    bytes_per_tick: int

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VolumeDecl":
        return cls(
            volume_id=str(data["volume_id"]),
            name=str(data.get("name", data["volume_id"])),
            role=str(data.get("role", "primary")),
            access_latency=int(data["access_latency"]),
            bytes_per_tick=int(data["bytes_per_tick"]),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "volume_id": self.volume_id,
            "name": self.name,
            "role": self.role,
            "access_latency": self.access_latency,
            "bytes_per_tick": self.bytes_per_tick,
        }


@dataclass(frozen=True)
class ShardSpec:
    shard_id: str
    param_version: str
    volume_id: str
    backup_volume_id: Optional[str]
    dependencies: Tuple[str, ...]
    size: int
    declared_digest: str
    retry_limit: int

    @classmethod
    def from_dict(cls, data: Dict[str, Any], param_version: str) -> "ShardSpec":
        backup = data.get("backup_volume_id")
        return cls(
            shard_id=str(data["shard_id"]),
            param_version=str(data.get("param_version", param_version)),
            volume_id=str(data["volume_id"]),
            backup_volume_id=str(backup) if backup else None,
            dependencies=tuple(str(dep) for dep in data.get("dependencies", [])),
            size=int(data["size"]),
            declared_digest=str(data["declared_digest"]),
            retry_limit=int(data.get("retry_limit", 2)),
        )


def parse_volumes(path_or_data: Any) -> Dict[str, VolumeDecl]:
    data = load_json(path_or_data) if not isinstance(path_or_data, (dict, list)) else path_or_data
    if isinstance(data, dict) and "volumes" in data:
        raw_volumes = data["volumes"]
    elif isinstance(data, list):
        raw_volumes = data
    else:
        raise ValueError("卷声明必须是 {'volumes': [...]} 或列表")
    volumes: Dict[str, VolumeDecl] = {}
    for item in raw_volumes:
        decl = VolumeDecl.from_dict(item)
        if decl.volume_id in volumes:
            raise ValueError(f"卷标识重复: {decl.volume_id}")
        volumes[decl.volume_id] = decl
    return volumes


def parse_manifest(path_or_data: Any) -> Tuple[str, List[ShardSpec]]:
    data = load_json(path_or_data) if not isinstance(path_or_data, (dict, list)) else path_or_data
    if isinstance(data, dict):
        version = str(data.get("param_version", "unknown"))
        raw_shards = data.get("shards", [])
    else:
        version = "unknown"
        raw_shards = data
    shards = [ShardSpec.from_dict(item, version) for item in raw_shards]
    ids = [shard.shard_id for shard in shards]
    if len(set(ids)) != len(ids):
        raise ValueError("分片标识存在重复")
    return version, shards


def detect_cycles(shards: List[ShardSpec]) -> Tuple[set, Dict[str, List[str]]]:
    """返回（参与环的分片集合, 每个环上节点对应的环路径）。"""
    ids = {shard.shard_id for shard in shards}
    graph: Dict[str, List[str]] = {
        shard.shard_id: [dep for dep in shard.dependencies if dep in ids] for shard in shards
    }
    cycle_members: set = set()
    cycle_paths: Dict[str, List[str]] = {}
    color: Dict[str, int] = {sid: 0 for sid in ids}  # 0=未访问 1=在栈中 2=完成

    def dfs(node: str, stack: List[str]) -> None:
        color[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            if color[nxt] == 0:
                dfs(nxt, stack)
            elif color[nxt] == 1:
                start = stack.index(nxt)
                cycle = stack[start:] + [nxt]
                for member in stack[start:]:
                    cycle_members.add(member)
                    cycle_paths.setdefault(member, cycle)
        stack.pop()
        color[node] = 2

    for sid in ids:
        if color[sid] == 0:
            dfs(sid, [])
    return cycle_members, cycle_paths


@dataclass
class MappingEntry:
    shard: ShardSpec
    volume: Optional[VolumeDecl]
    backup_volume: Optional[VolumeDecl]
    schedulable: bool
    reasons: List[str] = field(default_factory=list)
    cycle_path: Optional[List[str]] = None
    priority_key: Tuple[int, int, str] = (10**12, 0, "")
    priority_rationale: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "shard_id": self.shard.shard_id,
            "param_version": self.shard.param_version,
            "volume_id": self.shard.volume_id,
            "volume_name": self.volume.name if self.volume else None,
            "volume_access_latency": self.volume.access_latency if self.volume else None,
            "volume_bytes_per_tick": self.volume.bytes_per_tick if self.volume else None,
            "backup_volume_id": self.shard.backup_volume_id,
            "backup_volume_name": self.backup_volume.name if self.backup_volume else None,
            "dependencies": list(self.shard.dependencies),
            "size_bytes": self.shard.size,
            "declared_digest": self.shard.declared_digest,
            "retry_limit": self.shard.retry_limit,
            "schedulable": self.schedulable,
            "unschedulable_reasons": self.reasons,
            "cycle_path": self.cycle_path,
            "priority_key": {
                "volume_latency_asc": self.priority_key[0],
                "size_desc": -self.priority_key[1],
                "shard_id_asc": self.priority_key[2],
            },
            "priority_rationale": self.priority_rationale,
        }


def build_mapping(
    shards: List[ShardSpec], volumes: Dict[str, VolumeDecl]
) -> Dict[str, MappingEntry]:
    """为每个分片建立 卷/前驱/大小/摘要 映射，并判定可调度性与优先级依据。"""
    ids = {shard.shard_id for shard in shards}
    cycle_members, cycle_paths = detect_cycles(shards)
    entries: Dict[str, MappingEntry] = {}

    # 先计算直接原因（未知卷、悬空依赖、环）
    direct_reasons: Dict[str, List[str]] = {}
    for shard in shards:
        reasons: List[str] = []
        volume = volumes.get(shard.volume_id)
        if volume is None:
            reasons.append(f"引用不存在的存储卷 '{shard.volume_id}'（卷声明中无此卷）")
        missing_deps = [dep for dep in shard.dependencies if dep not in ids]
        if missing_deps:
            reasons.append(f"依赖前驱在清单中不存在: {', '.join(missing_deps)}")
        if shard.shard_id in cycle_members:
            path = cycle_paths.get(shard.shard_id, [])
            reasons.append("前驱依赖成环，环路径: " + " -> ".join(path))
        direct_reasons[shard.shard_id] = reasons

    # 传递性：依赖了不可调度分片的分片同样无法满足全部前驱先行
    unsched = {sid for sid, reasons in direct_reasons.items() if reasons}
    changed = True
    while changed:
        changed = False
        for shard in shards:
            if shard.shard_id in unsched:
                continue
            bad_dep = next((dep for dep in shard.dependencies if dep in unsched), None)
            if bad_dep is not None:
                unsched.add(shard.shard_id)
                direct_reasons[shard.shard_id].append(
                    f"前驱 '{bad_dep}' 不可调度，本分片无法满足全部前驱先行"
                )
                changed = True

    for shard in shards:
        volume = volumes.get(shard.volume_id)
        backup = volumes.get(shard.backup_volume_id) if shard.backup_volume_id else None
        reasons = list(direct_reasons[shard.shard_id])
        schedulable = not reasons
        if volume is not None:
            key = (volume.access_latency, -shard.size, shard.shard_id)
            key_repr = (
                f"卷访问延迟={volume.access_latency}t（升序），"
                f"字节={shard.size}B（降序，键取 -{shard.size}），"
                f"标识={shard.shard_id}（升序）"
            )
            rationale = (
                f"优先级依据键 ({volume.access_latency}, -{shard.size}, '{shard.shard_id}')："
                f"进入当前可用集合后按 {key_repr} 比较；"
                f"主卷 {volume.volume_id}「{volume.name}」。"
            )
        else:
            key = (10**12, -shard.size, shard.shard_id)
            rationale = (
                f"优先级依据键 (INF, -{shard.size}, '{shard.shard_id}')；"
                "主卷不存在，不参与可用集合排序。"
            )
        if not schedulable:
            rationale += " 判定：不可调度（" + "；".join(reasons) + "）。"
        entries[shard.shard_id] = MappingEntry(
            shard=shard,
            volume=volume,
            backup_volume=backup,
            schedulable=schedulable,
            reasons=reasons,
            cycle_path=cycle_paths.get(shard.shard_id),
            priority_key=key,
            priority_rationale=rationale,
        )
    return entries


def transitive_dependents(shard_id: str, shards: List[ShardSpec]) -> List[str]:
    """返回依赖 shard_id 的全部下游分片（不含自身），按清单顺序。"""
    dependents: Dict[str, List[str]] = {shard.shard_id: [] for shard in shards}
    for shard in shards:
        for dep in shard.dependencies:
            if dep in dependents:
                dependents[dep].append(shard.shard_id)
    result: List[str] = []
    seen = set()
    stack = list(dependents.get(shard_id, []))
    while stack:
        cur = stack.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        result.append(cur)
        stack.extend(dependents.get(cur, []))
    return result
