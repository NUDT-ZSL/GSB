"""Bone hierarchy validation and skinning-matrix palette construction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .constants import E_BIND, E_HIER
from .mathutil import decompose_skinning_matrix, inverse_rigid_matrix, transform_matrix
from .model import Bone, FramePose


@dataclass
class HierarchyValidation:
    ok: bool
    missing_parents: list[str] = field(default_factory=list)
    missing_parent_children: list[str] = field(default_factory=list)
    cycle_joints: list[str] = field(default_factory=list)
    message: str = ""

    @property
    def code(self) -> str | None:
        return None if self.ok else E_HIER


@dataclass
class PaletteResult:
    ok: bool
    code: str | None
    message: str
    missing_parents: list[str] = field(default_factory=list)
    missing_parent_children: list[str] = field(default_factory=list)
    cycle_joints: list[str] = field(default_factory=list)
    unknown_inverse_bind: list[str] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    world_transforms: dict[str, np.ndarray] = field(default_factory=dict)
    skinning_matrices: dict[str, np.ndarray] = field(default_factory=dict)
    skinning_rotations: dict[str, np.ndarray] = field(default_factory=dict)
    skinning_translations: dict[str, np.ndarray] = field(default_factory=dict)
    palette: np.ndarray | None = None


def _cycle_joints(bones: dict[str, Bone]) -> list[str]:
    state: dict[str, int] = {}
    stack: list[str] = []
    cycle_members: set[str] = set()

    def visit(name: str) -> None:
        state[name] = 1
        stack.append(name)
        parent = bones[name].parent
        if parent is not None and parent in bones:
            parent_state = state.get(parent, 0)
            if parent_state == 0:
                visit(parent)
            elif parent_state == 1:
                start = stack.index(parent)
                cycle_members.update(stack[start:])
        stack.pop()
        state[name] = 2

    for name in bones:
        if state.get(name, 0) == 0:
            visit(name)
    return [name for name in bones if name in cycle_members]


def validate_hierarchy(bones: dict[str, Bone]) -> HierarchyValidation:
    missing_pairs = [
        (bone.parent, name)
        for name, bone in bones.items()
        if bone.parent is not None and bone.parent not in bones
    ]
    missing_parents = list(dict.fromkeys(str(parent) for parent, _ in missing_pairs))
    missing_children = [name for _, name in missing_pairs]
    cycles = _cycle_joints(bones)
    if missing_pairs or cycles:
        parts = []
        if cycles:
            parts.append("cycle joints: " + ", ".join(cycles))
        if missing_pairs:
            parts.append(
                "missing parents: "
                + ", ".join(f"{parent} (child {child})" for parent, child in missing_pairs)
            )
        return HierarchyValidation(
            ok=False,
            missing_parents=missing_parents,
            missing_parent_children=missing_children,
            cycle_joints=cycles,
            message="; ".join(parts),
        )
    return HierarchyValidation(ok=True)


def topological_order(bones: dict[str, Bone]) -> list[str]:
    """Return parents before children, using stable insertion order."""
    validation = validate_hierarchy(bones)
    if not validation.ok:
        raise ValueError(f"{E_HIER}: {validation.message}")

    order: list[str] = []
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        parent = bones[name].parent
        if parent is not None:
            visit(parent)
        visited.add(name)
        order.append(name)

    for name in bones:
        visit(name)
    return order


def compute_bind_world_transforms(bones: dict[str, Bone]) -> dict[str, np.ndarray]:
    order = topological_order(bones)
    world: dict[str, np.ndarray] = {}
    for name in order:
        bone = bones[name]
        local = transform_matrix(bone.bind_local_rotation, bone.bind_local_translation)
        if bone.parent is None:
            world[name] = local
        else:
            world[name] = world[bone.parent] @ local
    return world


def compute_inverse_bind_matrices(bones: dict[str, Bone]) -> dict[str, np.ndarray]:
    world = compute_bind_world_transforms(bones)
    return {name: inverse_rigid_matrix(matrix) for name, matrix in world.items()}


def build_skinning_palette(
    bones: dict[str, Bone],
    pose: FramePose,
    inverse_bind: dict[str, np.ndarray],
) -> PaletteResult:
    """Build per-frame bone world transforms and skinning matrices.

    Hierarchy problems are reported as ``E_HIER`` and never raise.  The
    returned ``cycle_joints`` / ``missing_parents`` fields identify the
    offending joints.
    """
    validation = validate_hierarchy(bones)
    if not validation.ok:
        return PaletteResult(
            ok=False,
            code=E_HIER,
            message=validation.message,
            missing_parents=list(validation.missing_parents),
            missing_parent_children=list(validation.missing_parent_children),
            cycle_joints=list(validation.cycle_joints),
        )

    missing_bind = [name for name in bones if name not in inverse_bind]
    if missing_bind:
        return PaletteResult(
            ok=False,
            code=E_BIND,
            message="missing inverse bind matrices: " + ", ".join(missing_bind),
            unknown_inverse_bind=missing_bind,
            order=topological_order(bones),
        )

    order = topological_order(bones)
    world: dict[str, np.ndarray] = {}
    skinning: dict[str, np.ndarray] = {}
    skin_rotations: dict[str, np.ndarray] = {}
    skin_translations: dict[str, np.ndarray] = {}

    for name in order:
        bone = bones[name]
        q = pose.rotations.get(name, bone.bind_local_rotation)
        t = pose.translations.get(name, bone.bind_local_translation)
        local = transform_matrix(q, t)
        if bone.parent is None:
            world[name] = local
        else:
            world[name] = world[bone.parent] @ local

        matrix = world[name] @ np.asarray(inverse_bind[name], dtype=float)
        skinning[name] = matrix
        q_skin, t_skin = decompose_skinning_matrix(matrix)
        skin_rotations[name] = q_skin
        skin_translations[name] = t_skin

    palette = np.stack([skinning[name] for name in order], axis=0)
    return PaletteResult(
        ok=True,
        code=None,
        message="ok",
        order=order,
        world_transforms=world,
        skinning_matrices=skinning,
        skinning_rotations=skin_rotations,
        skinning_translations=skin_translations,
        palette=palette,
    )


def palette_to_dict(result: PaletteResult) -> dict[str, Any]:
    if not result.ok:
        return {
            "ok": False,
            "code": result.code,
            "message": result.message,
            "cycle_joints": result.cycle_joints,
            "missing_parents": result.missing_parents,
            "missing_parent_children": result.missing_parent_children,
        }
    return {
        "ok": True,
        "order": result.order,
        "world_transforms": {
            name: matrix.tolist() for name, matrix in result.world_transforms.items()
        },
        "skinning_matrices": {
            name: matrix.tolist() for name, matrix in result.skinning_matrices.items()
        },
    }

