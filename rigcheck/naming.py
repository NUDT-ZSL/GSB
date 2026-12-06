"""Canonical joint naming, left/right alias resolution and unit normalization.

The delivery files may use ``shoulder_L``, ``L_Shoulder``, ``shoulder.l``,
``LeftShoulder`` or ``左肩``; every name is resolved to the canonical skeleton id
before any indexing happens.  Unknown names raise :class:`JointNameError` with a
stable code instead of being guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .errors import JointNameError, UnitError

# Canonical joint order is parent-before-child and doubles as the bone index
# order used by the dense weight matrix and by every output ``joint_index``.
CANONICAL_JOINTS: list[str] = [
    "pelvis",
    "spine",
    "chest",
    "shoulder_L",
    "elbow_L",
    "wrist_L",
    "hand_L",
    "shoulder_R",
    "elbow_R",
    "wrist_R",
    "hand_R",
]

_BASE_ALIASES: dict[str, tuple[str, ...]] = {
    "pelvis": ("pelvis_root", "hip", "hips", "root", "骨盆", "髋"),
    "spine": ("spine1", "spine_1", "waist", "脊柱", "腰"),
    "chest": ("thorax", "chest_root", "ribcage", "胸腔", "胸"),
    "shoulder": ("shoulderjoint", "clavicle", "肩"),
    "elbow": ("elbowjoint", "肘"),
    "wrist": ("wristjoint", "腕"),
    "hand": ("handjoint", "palm", "手"),
}

# Explicit aliases for the symmetric arm joints, covering the naming conventions
# seen in mocap retarget deliveries (FBX/BVH-ish, CSV exports and Chinese).
_SYMMETRIC_PATTERNS: list[tuple[str, str, tuple[str, ...]]] = [
    ("shoulder", "L", (
        "l_shoulder", "shoulder_l", "shoulder.left", "shoulder.l",
        "left_shoulder", "shoulder_left", "lshoulder", "shoulderl",
        "leftshoulder", "shoulder_l_joint", "l_shoulder_joint",
        "左肩", "左肩膀",
    )),
    ("elbow", "L", (
        "l_elbow", "elbow_l", "elbow.left", "elbow.l",
        "left_elbow", "elbow_left", "lelbow", "elbowl",
        "leftelbow", "l_elbow_joint", "elbow_l_joint", "左肘",
    )),
    ("wrist", "L", (
        "l_wrist", "wrist_l", "wrist.left", "wrist.l",
        "left_wrist", "wrist_left", "lwrist", "wristl",
        "leftwrist", "l_wrist_joint", "wrist_l_joint", "左腕",
    )),
    ("hand", "L", (
        "l_hand", "hand_l", "hand.left", "hand.l",
        "left_hand", "hand_left", "lhand", "handl",
        "lefthand", "l_hand_joint", "hand_l_joint", "左手",
    )),
    ("shoulder", "R", (
        "r_shoulder", "shoulder_r", "shoulder.right", "shoulder.r",
        "right_shoulder", "shoulder_right", "rshoulder", "shoulderr",
        "rightshoulder", "r_shoulder_joint", "shoulder_r_joint",
        "右肩", "右肩膀",
    )),
    ("elbow", "R", (
        "r_elbow", "elbow_r", "elbow.right", "elbow.r",
        "right_elbow", "elbow_right", "relbow", "elbowr",
        "rightelbow", "r_elbow_joint", "elbow_r_joint", "右肘",
    )),
    ("wrist", "R", (
        "r_wrist", "wrist_r", "wrist.right", "wrist.r",
        "right_wrist", "wrist_right", "rwrist", "wristr",
        "rightwrist", "r_wrist_joint", "wrist_r_joint", "右腕",
    )),
    ("hand", "R", (
        "r_hand", "hand_r", "hand.right", "hand.r",
        "right_hand", "hand_right", "rhand", "handr",
        "righthand", "r_hand_joint", "hand_r_joint", "右手",
    )),
]


def _normalize_key(name: str) -> str:
    """Lower-case and collapse separators/case so ``Shoulder.L`` -> ``shoulder.l``."""
    text = str(name).strip().lower()
    text = text.replace(" ", "_").replace("-", "_").replace(".", "_")
    text = re.sub(r"_+", "_", text)
    return text.strip("_")


def build_alias_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for canonical in CANONICAL_JOINTS:
        index[_normalize_key(canonical)] = canonical

    for base, aliases in _BASE_ALIASES.items():
        canonical_root = {
            "pelvis": "pelvis", "spine": "spine", "chest": "chest",
        }.get(base)
        if canonical_root:
            for alias in (base, *aliases):
                index.setdefault(_normalize_key(alias), canonical_root)

    for base, side, aliases in _SYMMETRIC_PATTERNS:
        canonical = f"{base}_{side}"
        for alias in (f"{base}_{side}", *aliases):
            index[_normalize_key(alias)] = canonical

    # Camel-case variants such as ``LeftShoulder`` normalize to ``leftshoulder``
    # which is already covered; also register the raw camel form via the key
    # normalization above (it collapses nothing inside words, matching the
    # explicit ``leftshoulder`` aliases).
    return index


ALIAS_INDEX: dict[str, str] = build_alias_index()


def canonical_joint_name(name: str | int, *, known: set[str] | None = None) -> str:
    """Resolve a joint name/alias to a canonical id.

    ``known`` optionally restricts the result to the joints declared by the
    loaded skeleton (used to turn an alias that exists in the global table but
    is absent from this rig into :class:`JointNameError`).
    """
    if isinstance(name, int):
        if 0 <= name < len(CANONICAL_JOINTS):
            candidate = CANONICAL_JOINTS[name]
        else:
            raise JointNameError(
                f"Joint index {name} is outside the canonical range 0..{len(CANONICAL_JOINTS) - 1}",
                details={"raw": name, "code": "E_JOINT_NAME_UNKNOWN"},
            )
    else:
        raw = str(name).strip()
        if raw in CANONICAL_JOINTS:
            candidate = raw
        else:
            key = _normalize_key(raw)
            candidate = ALIAS_INDEX.get(key)
            if candidate is None:
                raise JointNameError(
                    f"Unknown joint name {raw!r}; no canonical id or symmetric alias matches.",
                    details={"raw": raw, "normalized": key},
                )

    if known is not None and candidate not in known:
        raise JointNameError(
            f"Joint {candidate!r} (from name {name!r}) is not present in the delivered skeleton.",
            details={"raw": name, "canonical": candidate, "known": sorted(known)},
        )
    return candidate


def joint_index(name: str | int, *, known_order: list[str] | None = None) -> int:
    """Return the dense bone index used by weights; defaults to canonical order."""
    canonical = canonical_joint_name(name, known=set(known_order) if known_order else None)
    order = known_order or CANONICAL_JOINTS
    if canonical not in order:
        raise JointNameError(
            f"Joint {canonical!r} has no index in the skeleton order.",
            details={"canonical": canonical, "order": order},
        )
    return order.index(canonical)


@dataclass(frozen=True)
class UnitRecord:
    """Canonical unit/coordinate contract for one dataset."""

    coordinate_system: str
    position_unit: str
    angle_unit: str
    time_unit: str
    fps: float
    dt_seconds: float
    position_scale_to_metre: float
    angle_scale_to_radian: float
    source_units: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "coordinate_system": self.coordinate_system,
            "canonical": {
                "position": "m",
                "angle": "rad",
                "time": "s",
                "frame": "index",
            },
            "declared_units": self.source_units,
            "fps": self.fps,
            "dt_seconds": self.dt_seconds,
            "conversion": {
                "position_to_metre": self.position_scale_to_metre,
                "angle_to_radian": self.angle_scale_to_radian,
            },
            "axes": "right-handed, +X right, +Y up, +Z toward viewer",
        }


_POSITION_SCALES = {"m": 1.0, "metre": 1.0, "meters": 1.0, "cm": 0.01, "centimetre": 0.01,
                   "mm": 0.001, "millimetre": 0.001, "inch": 0.0254, "in": 0.0254}
_ANGLE_SCALES = {"rad": 1.0, "radian": 1.0, "radians": 1.0, "deg": 0.017453292519943295,
                 "degree": 0.017453292519943295, "degrees": 0.017453292519943295}


def build_unit_record(scene: dict[str, Any]) -> UnitRecord:
    """Build the canonical unit record and validate declared conventions."""
    coord = str(scene.get("coordinate_system", "right_handed_y_up"))
    if coord not in {"right_handed_y_up", "right_handed_z_up"}:
        raise UnitError(
            f"Unsupported coordinate_system {coord!r}; expected right_handed_y_up or right_handed_z_up.",
            details={"coordinate_system": coord},
        )
    units = scene.get("units", {}) or {}
    pos_unit = str(units.get("position", "m")).lower()
    ang_unit = str(units.get("angle", "rad")).lower()
    time_unit = str(units.get("time", "s")).lower()
    if pos_unit not in _POSITION_SCALES:
        raise UnitError(f"Unsupported position unit {pos_unit!r}.", details={"unit": pos_unit})
    if ang_unit not in _ANGLE_SCALES:
        raise UnitError(f"Unsupported angle unit {ang_unit!r}.", details={"unit": ang_unit})
    if time_unit not in {"s", "sec", "second", "seconds"}:
        raise UnitError(f"Unsupported time unit {time_unit!r}; expected seconds.",
                        details={"unit": time_unit})
    fps = float(scene.get("fps", 30.0))
    if not (fps > 0.0 and fps < 1000.0):
        raise UnitError(f"Invalid fps {fps!r}.", details={"fps": fps})
    return UnitRecord(
        coordinate_system=coord,
        position_unit=pos_unit,
        angle_unit=ang_unit,
        time_unit=time_unit,
        fps=fps,
        dt_seconds=1.0 / fps,
        position_scale_to_metre=_POSITION_SCALES[pos_unit],
        angle_scale_to_radian=_ANGLE_SCALES[ang_unit],
        source_units={"position": pos_unit, "angle": ang_unit, "time": time_unit,
                      "coordinate_system": coord},
    )


def normalize_positions(array: Any, record: UnitRecord) -> Any:
    """Convert a position array to canonical metres and Y-up convention."""
    import numpy as np

    values = np.asarray(array, dtype=np.float64) * record.position_scale_to_metre
    if record.coordinate_system == "right_handed_z_up":
        # Z-up -> Y-up: (x, y, z)_zup maps to (x, z, -y)_yup to keep a
        # right-handed frame with +Y as up.
        values = values[..., [0, 2, 1]].copy()
        values[..., 2] *= -1.0
    return values


def normalize_angles(array: Any, record: UnitRecord) -> Any:
    import numpy as np

    return np.asarray(array, dtype=np.float64) * record.angle_scale_to_radian
