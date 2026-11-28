"""发型工程领域数据结构与业务异常定义。

全部结构都提供 ``to_dict`` / ``from_dict``，字段顺序固定，
以便把推演结果稳定地序列化到 JSON 中做逐字段比对。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

# 越界操作业务码（要求 7）
ERR_CUT_NEGATIVE = "E_CUT_NEGATIVE"
ERR_PERM_NEGATIVE = "E_PERM_NEGATIVE"
ERR_COLOR_OUT_OF_RANGE = "E_COLOR_OUT_OF_RANGE"
ERR_UNKNOWN_STRAND = "E_UNKNOWN_STRAND"

COLOR_MIN = 0
COLOR_MAX = 255

OP_CUT = "cut"
OP_PERM = "perm"
OP_DYE = "dye"
OPERATION_KINDS = (OP_CUT, OP_PERM, OP_DYE)


class BusinessError(ValueError):
    """造型操作违反业务约束时抛出。

    携带稳定业务码与出错操作序号（1 起），调用方据此拒绝执行，
    且不会破坏已提交的前序快照。
    """

    def __init__(self, code: str, op_index: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.op_index = op_index
        self.message = message

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "op_index": self.op_index,
            "message": self.message,
        }


@dataclass(frozen=True)
class Strand:
    """一束发丝的静态属性与初始状态。

    ``layer_order`` 越小表示层次越靠上（更靠前），上层遮挡下层。
    ``root_anchor`` 为二维正投影根部像素坐标（整数毫米网格）。
    """

    id: str
    name: str
    length_mm: int
    curl_radius_mm: int
    color: List[int]
    root_anchor: List[int]
    layer_order: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "length_mm": self.length_mm,
            "curl_radius_mm": self.curl_radius_mm,
            "color": list(self.color),
            "root_anchor": list(self.root_anchor),
            "layer_order": self.layer_order,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Strand":
        return cls(
            id=data["id"],
            name=data["name"],
            length_mm=int(data["length_mm"]),
            curl_radius_mm=int(data["curl_radius_mm"]),
            color=[int(channel) for channel in data["color"]],
            root_anchor=[int(coord) for coord in data["root_anchor"]],
            layer_order=int(data["layer_order"]),
        )


@dataclass(frozen=True)
class Operation:
    """带序号的造型指令。

    参数约定：

    * ``cut``  使用 ``cut_amount_mm``，截断该长度（夹到不小于 0）；
    * ``perm`` 使用 ``target_radius_mm``，覆盖卷曲半径；
    * ``dye``  使用 ``color``，整体覆盖颜色三元组。
    """

    index: int
    kind: str
    strand_id: str
    cut_amount_mm: int = 0
    target_radius_mm: int = 0
    color: List[int] = field(default_factory=lambda: [0, 0, 0])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "kind": self.kind,
            "strand_id": self.strand_id,
            "cut_amount_mm": self.cut_amount_mm,
            "target_radius_mm": self.target_radius_mm,
            "color": list(self.color),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Operation":
        return cls(
            index=int(data["index"]),
            kind=data["kind"],
            strand_id=data["strand_id"],
            cut_amount_mm=int(data.get("cut_amount_mm", 0)),
            target_radius_mm=int(data.get("target_radius_mm", 0)),
            color=[int(channel) for channel in data.get("color", [0, 0, 0])],
        )


@dataclass(frozen=True)
class TargetStrand:
    """单束发丝的目标值与三维度容差（均为非负整数）。"""

    strand_id: str
    length_mm: int
    curl_radius_mm: int
    color: List[int]
    length_tolerance_mm: int
    radius_tolerance_mm: int
    color_tolerance: List[int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "strand_id": self.strand_id,
            "length_mm": self.length_mm,
            "curl_radius_mm": self.curl_radius_mm,
            "color": list(self.color),
            "length_tolerance_mm": self.length_tolerance_mm,
            "radius_tolerance_mm": self.radius_tolerance_mm,
            "color_tolerance": list(self.color_tolerance),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TargetStrand":
        return cls(
            strand_id=data["strand_id"],
            length_mm=int(data["length_mm"]),
            curl_radius_mm=int(data["curl_radius_mm"]),
            color=[int(channel) for channel in data["color"]],
            length_tolerance_mm=int(data["length_tolerance_mm"]),
            radius_tolerance_mm=int(data["radius_tolerance_mm"]),
            color_tolerance=[int(channel) for channel in data["color_tolerance"]],
        )


@dataclass(frozen=True)
class TargetHairdo:
    """目标发型：逐束目标值、容差与整体轮廓容差。"""

    area_tolerance_mm2: int
    offset_tolerance_mm: float
    strands: List[TargetStrand]

    def strand(self, strand_id: str) -> TargetStrand:
        for target in self.strands:
            if target.strand_id == strand_id:
                return target
        raise KeyError(strand_id)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "area_tolerance_mm2": self.area_tolerance_mm2,
            "offset_tolerance_mm": self.offset_tolerance_mm,
            "strands": [target.to_dict() for target in self.strands],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TargetHairdo":
        return cls(
            area_tolerance_mm2=int(data["area_tolerance_mm2"]),
            offset_tolerance_mm=float(data["offset_tolerance_mm"]),
            strands=[TargetStrand.from_dict(item) for item in data["strands"]],
        )


@dataclass(frozen=True)
class Project:
    """一次推演的完整输入：发丝束、操作序列与目标发型。"""

    seed: int
    strands: List[Strand]
    operations: List[Operation]
    target: TargetHairdo

    def strand_ids(self) -> List[str]:
        return [strand.id for strand in self.strands]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.seed,
            "strands": [strand.to_dict() for strand in self.strands],
            "operations": [operation.to_dict() for operation in self.operations],
            "target": self.target.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Project":
        return cls(
            seed=int(data["seed"]),
            strands=[Strand.from_dict(item) for item in data["strands"]],
            operations=[Operation.from_dict(item) for item in data["operations"]],
            target=TargetHairdo.from_dict(data["target"]),
        )
