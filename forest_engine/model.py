"""Internal immutable-ish model objects for plans and execution."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ExprNode:
    node_id: str
    kind: str
    data_type: str
    null_semantics: str
    op: Optional[str] = None
    name: Optional[str] = None
    value: Any = None
    args: List["ExprNode"] = field(default_factory=list)
    nullable: Optional[bool] = None


@dataclass
class ProjectionItem:
    name: str
    expr: ExprNode


@dataclass
class AggregateSpec:
    agg_id: str
    name: str
    op: str
    input_expr: ExprNode
    data_type: str
    null_policy: str


@dataclass
class Operator:
    operator_id: str
    kind: str
    input: str
    predicate: Optional[ExprNode] = None
    outputs: List[ProjectionItem] = field(default_factory=list)
    group_by: List[str] = field(default_factory=list)
    aggregates: List[AggregateSpec] = field(default_factory=list)


@dataclass
class ColumnSpec:
    name: str
    data_type: str
    nullable: bool


@dataclass
class Plan:
    plan_id: str
    batch_size: int
    schema: Dict[str, ColumnSpec]
    operators: List[Operator]
    source_name: str = "source"


@dataclass
class Dataset:
    dataset_id: str
    schema: Dict[str, ColumnSpec]
    columns: Dict[str, List[Any]]

    @property
    def row_count(self) -> int:
        if not self.columns:
            return 0
        return len(next(iter(self.columns.values())))

    def row(self, index: int) -> Dict[str, Any]:
        return {name: values[index] for name, values in self.columns.items()}

    def batch(self, start: int, end: int) -> Dict[str, List[Any]]:
        return {name: values[start:end] for name, values in self.columns.items()}


@dataclass(frozen=True)
class FusionStage:
    stage_id: str
    kind: str
    operator_ids: Tuple[str, ...]
    covered_node_ids: Tuple[str, ...]
    filter_operator: Optional[str] = None
    project_operator: Optional[str] = None
