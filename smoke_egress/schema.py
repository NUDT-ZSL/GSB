"""Scene loading and business validation (requirement 1).

Validation rules
----------------
* required files and JSON/array structure (``E_SCHEMA`` / ``E_IO``);
* patch subdivision completeness: unique ids, valid frames/areas and
  area-budget checks against the corridor footprint / wall perimeter
  (a missing or duplicated patch breaks the area totals);
* light parameters inside ``[POWER_MIN_LM, POWER_MAX_LM]`` and consistent
  with their fixture patch exitance (``E_POWER``);
* extinction coefficients inside ``[BETA_MIN, BETA_MAX]`` (``E_EXTINCTION``).
"""

from __future__ import annotations
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    BETA_MAX,
    BETA_MIN,
    POWER_MAX_LM,
    POWER_MIN_LM,
    SCENE_SCHEMA,
)
from .errors import ExtinctionError, PowerError, SchemaError, SceneIOError
from .generator import CorridorSpec, Scene
from .geometry import Patch
from .smoke_field import SmokeField


REQUIRED_FILES = ("scene.json", "smoke_field.npz", "reference_irradiance.json")


def load_scene_dict(scene_dir: str | Path) -> dict[str, Any]:
    directory = Path(scene_dir)
    scene_path = directory / "scene.json"
    if not scene_path.is_file():
        raise SceneIOError(f"场景描述文件缺失: {scene_path}",
                           details={"path": str(scene_path)})
    try:
        with scene_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"scene.json 不是合法 JSON: {exc}",
                          issues=[{"field": "scene.json", "message": str(exc)}]) from exc
    for name in REQUIRED_FILES:
        if not (directory / name).is_file():
            raise SceneIOError(f"场景产物文件缺失: {directory / name}",
                                details={"path": str(directory / name)})
    if data.get("schema") != SCENE_SCHEMA:
        raise SchemaError(
            f"场景 schema 不匹配: 期望 {SCENE_SCHEMA}, 实际 {data.get('schema')}",
            issues=[{"field": "schema", "message": str(data.get("schema"))}])
    return data


def _patch_from_dict(data: dict[str, Any]) -> Patch:
    required = ("patch_id", "role", "center", "normal", "u", "half_u", "half_v")
    missing = [key for key in required if key not in data]
    if missing:
        raise SchemaError(f"面元记录缺少字段 {missing}: {data.get('patch_id', '?')}",
                          issues=[{"field": f"patches.{data.get('patch_id')}",
                                   "message": f"missing {missing}"}])
    return Patch.from_dict(data)


def load_scene(scene_dir: str | Path, *, validate: bool = True) -> Scene:
    data = load_scene_dict(scene_dir)
    directory = Path(scene_dir)
    spec = CorridorSpec(**{k: v for k, v in data["corridor"].items()
                           if k in CorridorSpec.__dataclass_fields__})
    patches = [_patch_from_dict(item) for item in data.get("patches", [])]
    field = SmokeField.load(directory, metadata=data.get("smoke_field", {}))
    scene = Scene(
        spec=spec,
        patches=patches,
        lights=list(data.get("lights", [])),
        viewpoints=list(data.get("viewpoints", [])),
        reference_points=list(data.get("reference_points", [])),
        form_factor_checks=list(data.get("form_factor_checks", [])),
        field=field,
        versions=dict(data.get("versions", {})),
        seed=int(data.get("seed", spec.seed)),
    )
    if validate:
        validate_scene(scene)
    return scene


def load_versions(scene_dir: str | Path) -> dict[str, str]:
    data = load_scene_dict(scene_dir)
    return {
        "smoke_version": str(data.get("versions", {}).get("smoke_version", "")),
        "light_config_version": str(data.get("versions", {}).get("light_config_version", "")),
        "scene_version": str(data.get("versions", {}).get("scene_version", "")),
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _finite_vector(values: Any) -> bool:
    try:
        arr = np.asarray(values, dtype=float)
        return arr.shape == (3,) and bool(np.all(np.isfinite(arr)))
    except (TypeError, ValueError):
        return False


def validate_scene(scene: Scene) -> dict[str, Any]:
    """Validate a loaded scene; raise the typed business error on first class
    of failure.  Returns the validation report on success."""
    schema_issues: list[dict[str, Any]] = []
    power_issues: list[dict[str, Any]] = []
    extinction_issues: list[dict[str, Any]] = []

    spec = scene.spec
    patches = scene.patches

    # ---- patch identity / geometry integrity ----
    if not patches:
        schema_issues.append({"field": "patches", "message": "面元列表为空"})
    ids = [p.patch_id for p in patches]
    seen: set[str] = set()
    for pid in ids:
        if pid in seen:
            schema_issues.append({"field": "patches", "message": f"面元 id 重复: {pid}"})
        seen.add(pid)
    by_id = {p.patch_id: p for p in patches}

    for patch in patches:
        if not _finite_vector(patch.center) or not _finite_vector(patch.normal) \
                or not _finite_vector(patch.u):
            schema_issues.append({"field": f"patches.{patch.patch_id}",
                                  "message": "中心/法向/轴向不是有限三维向量"})
            continue
        n = np.asarray(patch.normal, float)
        u = np.asarray(patch.u, float)
        if abs(np.linalg.norm(n) - 1.0) > 1e-6:
            schema_issues.append({"field": f"patches.{patch.patch_id}.normal",
                                  "message": f"法向未归一化 |n|={np.linalg.norm(n):.6f}"})
        if abs(float(u @ n)) > 1e-6:
            schema_issues.append({"field": f"patches.{patch.patch_id}.u",
                                  "message": "面元轴向与法向不正交"})
        if patch.half_u <= 0 or patch.half_v <= 0 or patch.area <= 0:
            schema_issues.append({"field": f"patches.{patch.patch_id}",
                                  "message": f"面元尺寸非法 half_u={patch.half_u}, half_v={patch.half_v}"})
        if not math.isfinite(patch.reflectance) or not (0.0 <= patch.reflectance <= 1.0):
            schema_issues.append({"field": f"patches.{patch.patch_id}.reflectance",
                                  "message": f"反射率越界: {patch.reflectance}"})
        if patch.emission < 0 or not math.isfinite(patch.emission):
            schema_issues.append({"field": f"patches.{patch.patch_id}.emission",
                                  "message": f"发射出射度非法: {patch.emission}"})

    # ---- subdivision completeness via area budgets ----
    floor_area = sum(p.area for p in patches if p.role == "floor")
    ceil_area = sum(p.area for p in patches if p.role == "ceiling")
    wall_area = sum(p.area for p in patches if p.role == "wall")
    expected_floor = spec.width * spec.total_length
    wall_edge_length = ((spec.lx + spec.half_width)  # S
                        + (spec.ly + spec.half_width)  # E
                        + (spec.ly - spec.half_width)  # W
                        + (spec.lx - spec.half_width))  # N
    expected_wall = wall_edge_length * spec.height
    for label, actual, expected in (
        ("floor", floor_area, expected_floor),
        ("ceiling", ceil_area, expected_floor),
        ("wall", wall_area, expected_wall),
    ):
        if expected > 0 and abs(actual - expected) > 1e-5 * max(1.0, expected):
            schema_issues.append({
                "field": f"patches[{label}]",
                "message": (f"{label} 面元总面积 {actual:.4f} m^2 与通道几何预算 "
                            f"{expected:.4f} m^2 不一致（缺失或重复面元）"),
                "actual_area": float(actual), "expected_area": float(expected),
            })

    role_counts: dict[str, int] = {}
    for p in patches:
        role_counts[p.role] = role_counts.get(p.role, 0) + 1
    for required_role in ("floor", "ceiling", "wall", "opening", "light"):
        if role_counts.get(required_role, 0) == 0:
            schema_issues.append({"field": "patches",
                                  "message": f"缺少 {required_role} 类面元"})

    # ---- lights ----
    light_ids: set[str] = set()
    for light in scene.lights:
        lid = str(light.get("light_id", "?"))
        if lid in light_ids:
            power_issues.append({"field": f"lights.{lid}.light_id",
                                 "message": f"光源 id 重复: {lid}"})
        light_ids.add(lid)
        power = light.get("power_lm")
        try:
            power_f = float(power)
        except (TypeError, ValueError):
            power_issues.append({"field": f"lights.{lid}.power_lm",
                                 "message": f"光源功率不是数值: {power!r}"})
            continue
        if not math.isfinite(power_f) or power_f < POWER_MIN_LM or power_f > POWER_MAX_LM:
            power_issues.append({
                "field": f"lights.{lid}.power_lm",
                "message": (f"光源 {lid} 功率 {power_f} lm 越界，"
                            f"合法范围 [{POWER_MIN_LM}, {POWER_MAX_LM}] lm"),
                "value": power_f, "legal_range": [POWER_MIN_LM, POWER_MAX_LM],
            })
        fixture_id = light.get("fixture_patch_id")
        fixture = by_id.get(str(fixture_id))
        if fixture is None:
            schema_issues.append({"field": f"lights.{lid}.fixture_patch_id",
                                  "message": f"光源 {lid} 引用的面元 {fixture_id} 缺失"})
        else:
            if fixture.role != "light":
                schema_issues.append({"field": f"patches.{fixture_id}.role",
                                      "message": f"光源挂载面元 {fixture_id} 角色为 {fixture.role}，应为 light"})
            expected_emission = power_f / fixture.area if math.isfinite(power_f) else 0.0
            if abs(fixture.emission - expected_emission) > 1e-6 * max(1.0, expected_emission):
                schema_issues.append({
                    "field": f"patches.{fixture_id}.emission",
                    "message": (f"光源 {lid} 功率与面元发射出射度不一致: "
                                f"emission={fixture.emission:.6f} 应为 {expected_emission:.6f} "
                                f"(power/area={fixture.area:.4f})"),
                })

    if len(scene.lights) == 0:
        schema_issues.append({"field": "lights", "message": "光源列表为空"})

    # ---- viewpoints ----
    if len(scene.viewpoints) < 2:
        schema_issues.append({"field": "viewpoints", "message": "观察视点序列至少需要 2 个"})
    boxes = None
    from .geometry import corridor_boxes
    boxes = corridor_boxes(spec.lx, spec.ly, spec.half_width, spec.height)
    from .geometry import segments_inside_union
    vp_pts = np.array([v["position"] for v in scene.viewpoints], dtype=float)
    if vp_pts.size:
        dummy_b = vp_pts + 1e-6 * np.array([0.0, 0.0, 1.0])
        inside = segments_inside_union(vp_pts, dummy_b, boxes)
        for v, ok in zip(scene.viewpoints, inside):
            if not ok:
                schema_issues.append({"field": f"viewpoints.{v.get('vp_id')}",
                                      "message": "视点落在通道几何体积之外"})

    # ---- analytic check references reference existing patches ----
    for check in scene.form_factor_checks:
        if check.get("kind") == "in_scene":
            for key in ("source_patch_id", "target_patch_id"):
                if check.get(key) not in by_id:
                    schema_issues.append({"field": f"form_factor_checks.{check.get('check_id')}.{key}",
                                          "message": f"核对对引用缺失面元 {check.get(key)}"})
        if not math.isfinite(float(check.get("f_analytic", -1))):
            schema_issues.append({"field": f"form_factor_checks.{check.get('check_id')}",
                                  "message": "解析核对值非有限数"})

    # ---- smoke field range ----
    try:
        scene.field.validate_range()
    except ExtinctionError as exc:
        extinction_issues.append(exc.to_dict())

    # ---- raise in business-code priority ----
    if extinction_issues:
        raise ExtinctionError(
            "消光系数校验失败，拒绝继续求解（E_EXTINCTION）",
            details={"issues": extinction_issues})
    if power_issues:
        raise PowerError(
            "光源功率校验失败，拒绝继续求解（E_POWER）",
            details={"issues": power_issues})
    if schema_issues:
        raise SchemaError(
            "场景面元划分/结构校验失败，拒绝继续求解（E_SCHEMA）",
            issues=schema_issues)

    return validation_report(scene, role_counts, floor_area, ceil_area, wall_area)


def validation_report(scene: Scene, role_counts: dict[str, int] | None = None,
                     floor_area: float | None = None,
                     ceil_area: float | None = None,
                     wall_area: float | None = None) -> dict[str, Any]:
    patches = scene.patches
    if role_counts is None:
        role_counts: dict[str, int] = {}
        for p in patches:
            role_counts[p.role] = role_counts.get(p.role, 0) + 1
    if floor_area is None:
        floor_area = sum(p.area for p in patches if p.role == "floor")
    if ceil_area is None:
        ceil_area = sum(p.area for p in patches if p.role == "ceiling")
    if wall_area is None:
        wall_area = sum(p.area for p in patches if p.role == "wall")
    return {
        "valid": True,
        "schema": SCENE_SCHEMA,
        "seed": scene.seed,
        "versions": scene.versions,
        "patch_count": len(patches),
        "role_counts": role_counts,
        "area_by_role": {
            "floor": float(floor_area),
            "ceiling": float(ceil_area),
            "wall": float(wall_area),
            "opening": float(sum(p.area for p in patches if p.role == "opening")),
            "light": float(sum(p.area for p in patches if p.role == "light")),
        },
        "patches": [
            {"patch_id": p.patch_id, "role": p.role, "zone": p.zone,
             "area_m2": p.area, "center": list(p.center),
             "reflectance": p.reflectance, "emission_exitance": p.emission,
             "light_id": p.light_id}
            for p in patches
        ],
        "lights": [
            {"light_id": l["light_id"], "name": l["name"],
             "location_role": l["location_role"], "power_lm": l["power_lm"],
             "position": l["position"], "fixture_patch_id": l["fixture_patch_id"],
             "fixture_area_m2": l.get("fixture_area")}
            for l in scene.lights
        ],
        "viewpoint_count": len(scene.viewpoints),
        "reference_point_count": len(scene.reference_points),
        "form_factor_check_count": len(scene.form_factor_checks),
        "smoke": scene.field.metadata(),
    }
