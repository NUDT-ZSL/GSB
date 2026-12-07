"""骨架拓扑、关节层级、Euler 正向运动学与关节几何角/活动度表。

坐标约定：单位米，Y 轴向上，角色面朝 +Z，+X 为角色右侧（因此左侧节点 id 以 ``_l`` 结尾）。
关节局部旋转为 Euler 角 ``(rx, ry, rz)``（度），矩阵合成顺序 ``R = Rz(rz) @ Ry(ry) @ Rx(rx)``。
FK 约定：节点 j 的世界位置 ``P[j] = P[parent] + R_world[parent] @ rest_offset[j]``，
世界朝向 ``R_world[j] = R_world[parent] @ Rot(rot[j])``；根节点位置即根位移。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .config import canonical_hash
from .errors import InputLoadError

AXES = ("x", "y", "z")


@dataclass
class JointSpec:
    id: str
    parent: str | None
    rest_offset: tuple[float, float, float]
    category: str  # root / spine / arm / leg
    chain: str  # root / left / right
    primary_child: str | None = None
    rom_euler_deg: dict[str, tuple[float, float]] = field(default_factory=dict)
    bend_limit_deg: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parent": self.parent,
            "rest_offset": list(self.rest_offset),
            "category": self.category,
            "chain": self.chain,
            "primary_child": self.primary_child,
            "rom_euler_deg": {k: list(v) for k, v in self.rom_euler_deg.items()},
            "bend_limit_deg": self.bend_limit_deg,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JointSpec":
        rom = {
            axis: (float(pair[0]), float(pair[1]))
            for axis, pair in (data.get("rom_euler_deg") or {}).items()
        }
        bend = data.get("bend_limit_deg")
        return cls(
            id=str(data["id"]),
            parent=data.get("parent"),
            rest_offset=tuple(float(v) for v in data["rest_offset"]),  # type: ignore[arg-type]
            category=str(data.get("category", "joint")),
            chain=str(data.get("chain", "root")),
            primary_child=data.get("primary_child"),
            rom_euler_deg=rom,
            bend_limit_deg=None if bend is None else float(bend),
        )


def euler_xyz_matrix(angles_deg: np.ndarray) -> np.ndarray:
    """单个 (3,) Euler 角 -> (3,3) 旋转矩阵，R = Rz @ Ry @ Rx。"""
    rx, ry, rz = np.deg2rad(np.asarray(angles_deg, dtype=float))
    cx, sx = np.cos(rx), np.sin(rx)
    cy, sy = np.cos(ry), np.sin(ry)
    cz, sz = np.cos(rz), np.sin(rz)
    rot_x = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]])
    rot_y = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    rot_z = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]])
    return rot_z @ rot_y @ rot_x


def euler_xyz_matrices(angles_deg: np.ndarray) -> np.ndarray:
    """批量 Euler 角 (..., 3) -> 旋转矩阵 (..., 3, 3)。"""
    angles = np.deg2rad(np.asarray(angles_deg, dtype=float))
    rx, ry, rz = angles[..., 0], angles[..., 1], angles[..., 2]
    cx, sx = np.cos(rx), np.sin(rx)
    cy, sy = np.cos(ry), np.sin(ry)
    cz, sz = np.cos(rz), np.sin(rz)
    zero = np.zeros_like(rx)
    one = np.ones_like(rx)
    rot_x = np.stack(
        [
            np.stack([one, zero, zero], axis=-1),
            np.stack([zero, cx, -sx], axis=-1),
            np.stack([zero, sx, cx], axis=-1),
        ],
        axis=-2,
    )
    rot_y = np.stack(
        [
            np.stack([cy, zero, sy], axis=-1),
            np.stack([zero, one, zero], axis=-1),
            np.stack([-sy, zero, cy], axis=-1),
        ],
        axis=-2,
    )
    rot_z = np.stack(
        [
            np.stack([cz, -sz, zero], axis=-1),
            np.stack([sz, cz, zero], axis=-1),
            np.stack([zero, zero, one], axis=-1),
        ],
        axis=-2,
    )
    return rot_z @ rot_y @ rot_x


def normalize_vectors(vectors: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.maximum(norms, eps)


def angle_between_deg(v1: np.ndarray, v2: np.ndarray) -> np.ndarray:
    """最后一维为 3 的向量间夹角（度），输出形状为前缀形状。"""
    u1 = normalize_vectors(v1)
    u2 = normalize_vectors(v2)
    cosine = np.sum(u1 * u2, axis=-1)
    return np.rad2deg(np.arccos(np.clip(cosine, -1.0, 1.0)))


class Skeleton:
    """带父子层级的骨架，节点顺序保证父先于子。"""

    def __init__(self, spec: dict[str, Any]):
        self.version: str = str(spec.get("skeleton_version", "unknown"))
        self.units: str = str(spec.get("units", "meters"))
        self.up_axis: str = str(spec.get("up_axis", "y"))
        self.forward_axis: str = str(spec.get("forward_axis", "+z"))
        self.foot_markers: list[str] = list(spec.get("foot_markers", []))
        self.foot_contact_height_m: float = float(
            spec.get("foot_contact_height_m", 0.10)
        )
        raw_joints = [JointSpec.from_dict(j) for j in spec["joints"]]
        self.joints: list[JointSpec] = self._topological_order(raw_joints)
        self.ids: list[str] = [j.id for j in self.joints]
        self.index: dict[str, int] = {j.id: i for i, j in enumerate(self.joints)}
        self.by_id: dict[str, JointSpec] = {j.id: j for j in self.joints}
        self.children: dict[str, list[str]] = {j.id: [] for j in self.joints}
        self.parent_of: dict[str, str | None] = {}
        roots: list[str] = []
        for joint in self.joints:
            self.parent_of[joint.id] = joint.parent
            if joint.parent is None:
                roots.append(joint.id)
            else:
                if joint.parent not in self.by_id:
                    raise InputLoadError(
                        f"骨架节点 {joint.id} 的父节点 {joint.parent} 不存在",
                        details={"joint": joint.id, "parent": joint.parent},
                    )
                self.children[joint.parent].append(joint.id)
        if len(roots) != 1:
            raise InputLoadError(
                f"骨架必须恰有一个根节点，当前发现 {len(roots)} 个: {roots}",
                details={"roots": roots},
            )
        self.root_id = roots[0]
        self.rest_offsets = np.array(
            [j.rest_offset for j in self.joints], dtype=float
        )

    @staticmethod
    def _topological_order(joints: list[JointSpec]) -> list[JointSpec]:
        by_id = {j.id: j for j in joints}
        ordered: list[JointSpec] = []
        visited: set[str] = set()

        def visit(joint: JointSpec, stack: tuple[str, ...]) -> None:
            if joint.id in visited:
                return
            if joint.id in stack:
                raise InputLoadError(
                    f"骨架父子关系存在环: {' -> '.join(stack + (joint.id,))}"
                )
            if joint.parent is not None:
                if joint.parent not in by_id:
                    raise InputLoadError(
                        f"骨架节点 {joint.id} 的父节点 {joint.parent} 不存在"
                    )
                visit(by_id[joint.parent], stack + (joint.id,))
            visited.add(joint.id)
            ordered.append(joint)

        for joint in joints:
            visit(joint, ())
        return ordered

    @classmethod
    def from_file(cls, path: str | Path) -> "Skeleton":
        try:
            spec = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise InputLoadError(f"骨架文件不存在: {path}") from exc
        except json.JSONDecodeError as exc:
            raise InputLoadError(f"骨架 JSON 解析失败 {path}: {exc}") from exc
        return cls(spec)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skeleton_version": self.version,
            "units": self.units,
            "up_axis": self.up_axis,
            "forward_axis": self.forward_axis,
            "foot_markers": self.foot_markers,
            "foot_contact_height_m": self.foot_contact_height_m,
            "joints": [j.to_dict() for j in self.joints],
        }

    def topology_hash(self) -> str:
        """骨架拓扑与活动度表的规范化哈希（快照守卫使用）。"""
        return canonical_hash(self.to_dict())

    def chain_members(self, chain: str) -> list[str]:
        return [j.id for j in self.joints if j.chain == chain]

    def category_members(self, category: str) -> list[str]:
        return [j.id for j in self.joints if j.category == category]

    def primary_child_of(self, joint_id: str) -> str | None:
        spec = self.by_id[joint_id]
        if spec.primary_child and spec.primary_child in self.index:
            return spec.primary_child
        kids = self.children.get(joint_id, [])
        return kids[0] if kids else None

    def forward_kinematics(
        self,
        rotations_deg: np.ndarray,
        root_positions: np.ndarray,
    ) -> np.ndarray:
        """逐帧 FK。

        参数:
            rotations_deg: (T, J, 3) 每关节 Euler 角（度），顺序与 ``self.ids`` 一致。
            root_positions: (T, 3) 根节点世界位移。
        返回:
            positions: (T, J, 3) 每个标记点（关节节点）的世界坐标。
        """
        rotations = np.asarray(rotations_deg, dtype=float)
        roots = np.asarray(root_positions, dtype=float)
        if rotations.shape[:2] != (roots.shape[0], len(self.ids)):
            raise InputLoadError(
                "FK 输入形状不匹配",
                details={
                    "rotations_shape": list(rotations.shape),
                    "root_shape": list(roots.shape),
                    "joint_count": len(self.ids),
                },
            )
        time_steps = rotations.shape[0]
        matrices = euler_xyz_matrices(rotations)  # (T, J, 3, 3)
        world_rot = np.empty((time_steps, len(self.ids), 3, 3))
        positions = np.empty((time_steps, len(self.ids), 3))
        for j, joint in enumerate(self.joints):
            if joint.parent is None:
                positions[:, j, :] = roots
                world_rot[:, j, :, :] = matrices[:, j, :, :]
            else:
                parent_idx = self.index[joint.parent]
                offset = self.rest_offsets[j]
                rotated_offset = np.einsum(
                    "tij,j->ti", world_rot[:, parent_idx, :, :], offset
                )
                positions[:, j, :] = positions[:, parent_idx, :] + rotated_offset
                world_rot[:, j, :, :] = (
                    world_rot[:, parent_idx, :, :] @ matrices[:, j, :, :]
                )
        return positions

    def geometric_bend_angles(self, positions: np.ndarray) -> np.ndarray:
        """计算每个关节沿主链的折角（度，0=笔直），形状 (T, J)。

        对膝/肘这类父子段在静息态共线的铰链关节，该值即解剖屈曲角。
        """
        positions = np.asarray(positions, dtype=float)
        time_steps = positions.shape[0]
        bends = np.full((time_steps, len(self.ids)), np.nan)
        for j, joint in enumerate(self.joints):
            child_id = self.primary_child_of(joint.id)
            if joint.parent is None or child_id is None:
                continue
            parent_idx = self.index[joint.parent]
            child_idx = self.index[child_id]
            incoming = positions[:, j, :] - positions[:, parent_idx, :]
            outgoing = positions[:, child_idx, :] - positions[:, j, :]
            bends[:, j] = angle_between_deg(incoming, outgoing)
        return bends

    def euler_limit_violations(
        self, rotations_deg: np.ndarray
    ) -> list[dict[str, Any]]:
        """逐帧逐轴核对 Euler 活动度表，返回越限行（不含帧归因）。"""
        rows: list[dict[str, Any]] = []
        rotations = np.asarray(rotations_deg, dtype=float)
        for f in range(rotations.shape[0]):
            for j, joint in enumerate(self.joints):
                for axis_index, axis in enumerate(AXES):
                    bounds = joint.rom_euler_deg.get(axis)
                    if bounds is None:
                        continue
                    value = float(rotations[f, j, axis_index])
                    lo, hi = bounds
                    if value < lo or value > hi:
                        bound = lo if value < lo else hi
                        rows.append(
                            {
                                "frame": f,
                                "joint": joint.id,
                                "metric": f"euler_{axis}",
                                "angle_deg": round(value, 4),
                                "limit_deg": float(bound),
                                "excess_deg": round(
                                    (lo - value) if value < lo else (value - hi), 4
                                ),
                                "axis": axis,
                            }
                        )
        return rows

    def bend_limit_violations(
        self, positions: np.ndarray
    ) -> list[dict[str, Any]]:
        """对配置了 bend_limit_deg 的关节核对几何折角。"""
        bends = self.geometric_bend_angles(positions)
        rows: list[dict[str, Any]] = []
        for j, joint in enumerate(self.joints):
            if joint.bend_limit_deg is None:
                continue
            limit = joint.bend_limit_deg
            for f in range(bends.shape[0]):
                value = float(bends[f, j])
                if np.isfinite(value) and value > limit:
                    rows.append(
                        {
                            "frame": f,
                            "joint": joint.id,
                            "metric": "bend",
                            "angle_deg": round(value, 4),
                            "limit_deg": float(limit),
                            "excess_deg": round(value - limit, 4),
                            "axis": "flexion",
                        }
                    )
        return rows


def default_humanoid_spec() -> dict[str, Any]:
    """构造题内固定的 23 节点人形骨架（含关节活动度表与足部标记）。"""

    def rom(
        x: tuple[float, float] | None = None,
        y: tuple[float, float] | None = None,
        z: tuple[float, float] | None = None,
    ) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        if x is not None:
            out["x"] = list(x)
        if y is not None:
            out["y"] = list(y)
        if z is not None:
            out["z"] = list(z)
        return out

    joints: list[dict[str, Any]] = [
        {
            "id": "root",
            "parent": None,
            "rest_offset": [0.0, 0.0, 0.0],
            "category": "root",
            "chain": "root",
            "primary_child": "spine",
            "rom_euler_deg": rom((-25, 25), (-180, 180), (-15, 15)),
        },
        {
            "id": "spine",
            "parent": "root",
            "rest_offset": [0.0, 0.10, 0.0],
            "category": "spine",
            "chain": "root",
            "primary_child": "chest",
            "rom_euler_deg": rom((-30, 30), (-20, 20), (-10, 10)),
        },
        {
            "id": "chest",
            "parent": "spine",
            "rest_offset": [0.0, 0.20, 0.0],
            "category": "spine",
            "chain": "root",
            "primary_child": "neck",
            "rom_euler_deg": rom((-35, 35), (-25, 25), (-12, 12)),
        },
        {
            "id": "neck",
            "parent": "chest",
            "rest_offset": [0.0, 0.12, 0.0],
            "category": "spine",
            "chain": "root",
            "primary_child": "head",
            "rom_euler_deg": rom((-40, 40), (-60, 60), (-25, 25)),
        },
        {
            "id": "head",
            "parent": "neck",
            "rest_offset": [0.0, 0.11, 0.0],
            "category": "spine",
            "chain": "root",
            "primary_child": None,
            "rom_euler_deg": rom((-45, 45), (-70, 70), (-30, 30)),
        },
    ]

    for side, sign, chain in (("l", -1.0, "left"), ("r", 1.0, "right")):
        joints.extend(
            [
                {
                    "id": f"shoulder_{side}",
                    "parent": "chest",
                    "rest_offset": [0.19 * sign, 0.07, 0.0],
                    "category": "arm",
                    "chain": chain,
                    "primary_child": f"elbow_{side}",
                    "rom_euler_deg": rom((-170, 60), (-40, 40), (-60, 60)),
                },
                {
                    "id": f"elbow_{side}",
                    "parent": f"shoulder_{side}",
                    "rest_offset": [0.0, -0.27, 0.0],
                    "category": "arm",
                    "chain": chain,
                    "primary_child": f"wrist_{side}",
                    "rom_euler_deg": rom((-12, 150), (-20, 20), (-15, 15)),
                    "bend_limit_deg": 150.0,
                },
                {
                    "id": f"wrist_{side}",
                    "parent": f"elbow_{side}",
                    "rest_offset": [0.0, -0.25, 0.0],
                    "category": "arm",
                    "chain": chain,
                    "primary_child": f"hand_{side}",
                    "rom_euler_deg": rom((-70, 70), (-60, 60), (-40, 40)),
                },
                {
                    "id": f"hand_{side}",
                    "parent": f"wrist_{side}",
                    "rest_offset": [0.0, -0.09, 0.0],
                    "category": "arm",
                    "chain": chain,
                    "primary_child": None,
                    "rom_euler_deg": rom((-60, 60), (-60, 60), (-40, 40)),
                },
                {
                    "id": f"hip_{side}",
                    "parent": "root",
                    "rest_offset": [0.105 * sign, -0.02, 0.0],
                    "category": "leg",
                    "chain": chain,
                    "primary_child": f"knee_{side}",
                    "rom_euler_deg": rom((-120, 30), (-30, 30), (-25, 25)),
                },
                {
                    "id": f"knee_{side}",
                    "parent": f"hip_{side}",
                    "rest_offset": [0.0, -0.42, 0.0],
                    "category": "leg",
                    "chain": chain,
                    "primary_child": f"ankle_{side}",
                    "rom_euler_deg": rom((-12, 150), (-30, 30), (-20, 20)),
                    "bend_limit_deg": 150.0,
                },
                {
                    "id": f"ankle_{side}",
                    "parent": f"knee_{side}",
                    "rest_offset": [0.0, -0.40, 0.0],
                    "category": "leg",
                    "chain": chain,
                    "primary_child": f"toe_{side}",
                    "rom_euler_deg": rom((-45, 60), (-30, 30), (-20, 20)),
                },
                {
                    "id": f"toe_{side}",
                    "parent": f"ankle_{side}",
                    "rest_offset": [0.0, -0.045, 0.17],
                    "category": "leg",
                    "chain": chain,
                    "primary_child": None,
                    "rom_euler_deg": rom((-40, 40), (-45, 45), (-20, 20)),
                },
                {
                    "id": f"heel_{side}",
                    "parent": f"ankle_{side}",
                    "rest_offset": [0.0, -0.035, -0.085],
                    "category": "leg",
                    "chain": chain,
                    "primary_child": None,
                    "rom_euler_deg": rom((-40, 40), (-45, 45), (-20, 20)),
                },
            ]
        )

    return {
        "skeleton_version": "gsb-humanoid-v1",
        "units": "meters",
        "up_axis": "y",
        "forward_axis": "+z",
        "foot_contact_height_m": 0.10,
        "foot_markers": [
            "ankle_l",
            "toe_l",
            "heel_l",
            "ankle_r",
            "toe_r",
            "heel_r",
        ],
        "joints": joints,
    }


def write_skeleton_file(path: str | Path, spec: dict[str, Any] | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(spec or default_humanoid_spec(), ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    return path
