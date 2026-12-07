"""批次清单、制品声明与依赖图的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Tuple

from .versioning import Version, VersionRange


@dataclass(frozen=True)
class ArtifactDecl:
    """批次对某个制品的产出声明。"""

    name: str
    category: str
    version: Version
    payload: str
    checksum: str


@dataclass(frozen=True)
class DependencyDecl:
    """批次对某个前置制品的消费声明（含可接受版本范围）。"""

    artifact: str
    version_range: VersionRange


@dataclass(frozen=True)
class BatchManifest:
    """一台终端上传的一个离线批次清单。"""

    batch_id: str
    terminal_id: str
    terminal_priority: int
    upload_seq: int
    produces: Tuple[ArtifactDecl, ...]
    depends_on: Tuple[DependencyDecl, ...]
    source_file: str


@dataclass(frozen=True)
class DuplicateUpload:
    """同一批次重复上传的去重记录（保留 upload_seq 最大者）。"""

    batch_id: str
    kept_file: str
    discarded_file: str
    kept_seq: int
    discarded_seq: int


@dataclass(frozen=True)
class Edge:
    """批次-制品依赖图上的一条有向边：``src`` 产出 ``artifact`` 供 ``dst`` 消费。"""

    src: str
    dst: str
    artifact: str
    producer_version: Version
    required_range: VersionRange
    satisfies: bool


@dataclass
class DependencyGraph:
    """以批次为节点、以前置产出关系为有向边的依赖图。"""

    batches: Dict[str, BatchManifest]
    edges: List[Edge]
    adjacency: Dict[str, List[str]]
    predecessors: Dict[str, List[str]]
    indegree: Dict[str, int]
    outgoing: Dict[str, List[Edge]]
    incoming: Dict[str, List[Edge]]
    producers: Dict[str, List[Tuple[str, ArtifactDecl]]]
    duplicates: List[DuplicateUpload]
    parse_errors: List[str] = field(default_factory=list)

    @property
    def node_count(self) -> int:
        return len(self.batches)

    @property
    def edge_count(self) -> int:
        return len(self.edges)

    def predecessor_set(self, batch_id: str) -> FrozenSet[str]:
        return frozenset(self.predecessors.get(batch_id, ()))

    def as_dict(self) -> dict:
        """依赖图的可 JSON 化摘要（业务要求 1 的输出）。"""
        return {
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "nodes": [
                {
                    "batch_id": batch_id,
                    "terminal_id": manifest.terminal_id,
                    "indegree": self.indegree[batch_id],
                    "direct_predecessors": sorted(self.predecessor_set(batch_id)),
                }
                for batch_id, manifest in sorted(self.batches.items())
            ],
            "edges": [
                {
                    "src": edge.src,
                    "dst": edge.dst,
                    "artifact": edge.artifact,
                    "producer_version": str(edge.producer_version),
                    "required_range": str(edge.required_range),
                    "satisfies": edge.satisfies,
                }
                for edge in self.edges
            ],
            "duplicate_uploads": [
                {
                    "batch_id": item.batch_id,
                    "kept_file": item.kept_file,
                    "discarded_file": item.discarded_file,
                    "kept_seq": item.kept_seq,
                    "discarded_seq": item.discarded_seq,
                }
                for item in self.duplicates
            ],
            "parse_errors": list(self.parse_errors),
        }


@dataclass(frozen=True)
class BlockedDependency:
    """单个依赖制品未满足时的阻塞明细。"""

    artifact: str
    required_range: str
    block_type: str  # "artifact_missing" | "version_mismatch"
    detail: str
    candidate_versions: Tuple[str, ...]


@dataclass(frozen=True)
class RootCause:
    """阻塞批次的根因追溯报告条目。"""

    batch_id: str
    artifact: str
    block_type: str
    path: Tuple[str, ...]
    path_artifacts: Tuple[str, ...]
    root_node: str
    root_kind: str
    required_range: str
    candidate_versions: Tuple[str, ...]


@dataclass(frozen=True)
class CycleInfo:
    """循环依赖诊断结果（强连通分量）。"""

    component: Tuple[str, ...]
    artifacts: Tuple[str, ...]
    self_loop: bool
    entries: Tuple[dict, ...]


@dataclass(frozen=True)
class WeightedChoice:
    """某一轮合并裁决中被选中批次的加权分解。"""

    round_index: int
    batch_id: str
    ready_time: int
    terminal_priority: int
    waited_rounds: int
    score: float
    score_parts: dict


@dataclass(frozen=True)
class MergedArtifact:
    """统一巡检制品的最终合并结果。"""

    name: str
    category: str
    final_version: str
    source_batches: Tuple[str, ...]
    candidate_versions: Tuple[str, ...]
    payloads: Tuple[str, ...]
    checksums: Tuple[str, ...]
    conflict: bool
    conflict_detail: Optional[str]
    consumers: Tuple[str, ...]


@dataclass(frozen=True)
class PromotionVerdict:
    """单个制品的提升裁决。"""

    artifact: str
    category: str
    promoted: bool
    rule_id: Optional[str]
    final_version: str
    unmet_conditions: Tuple[str, ...]
    min_required_version: Optional[str]
    all_consumers_merged: bool
    has_conflict: bool
