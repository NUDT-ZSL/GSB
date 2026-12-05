from __future__ import annotations

import math
from typing import Any

from .errors import VerificationError

STRATEGY_KEYS = ("bsdf", "light", "cosine")

DEFAULT_CONFIG: dict[str, Any] = {
    "record_version": "v001",
    "seed": 20261206,
    "width": 48,
    "height": 32,
    "rounds": 4,
    "samples_per_round": 8,
    "max_depth": 4,
    "strategy_ratios": {"bsdf": 0.45, "light": 0.35, "cosine": 0.20},
    "caustic_layers": 2048,
    "caustic_reference_layers": 16384,
    "caustic_grid": [160, 120],
    "caustic_threshold_quantile": 0.985,
    "convergence_budgets": [8, 16, 32, 64],
    "reference_samples": 32,
    "output_root": "records/versions",
    "diagnostic_path": "artifacts/last_diagnostic.json",
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def normalize_config(config: dict[str, Any]) -> dict[str, Any]:
    merged = dict(DEFAULT_CONFIG)
    merged.update(config or {})
    ratios = dict(DEFAULT_CONFIG["strategy_ratios"])
    ratios.update((config or {}).get("strategy_ratios", {}) or {})
    merged["strategy_ratios"] = {key: float(ratios[key]) for key in STRATEGY_KEYS}
    if isinstance(merged.get("caustic_grid"), list):
        merged["caustic_grid"] = [int(v) for v in merged["caustic_grid"]]
    if isinstance(merged.get("convergence_budgets"), list):
        merged["convergence_budgets"] = [int(v) for v in merged["convergence_budgets"]]
    return merged


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    cfg = normalize_config(config)

    ratios = cfg["strategy_ratios"]
    for key in STRATEGY_KEYS:
        value = ratios.get(key)
        if not _is_number(value):
            raise VerificationError(
                "SCENE_SCHEMA_INVALID",
                f"采样占比字段 strategy_ratios.{key} 不是有限数值",
                field=f"strategy_ratios.{key}",
                location="sampling_config",
                exit_code=2,
            )
        if float(value) < 0.0 or float(value) > 1.0:
            raise VerificationError(
                "WEIGHT_SUM_INVALID",
                f"采样占比 strategy_ratios.{key}={value} 超出 [0,1]",
                field=f"strategy_ratios.{key}",
                location="sampling_config",
                exit_code=2,
            )
    total = sum(float(ratios[key]) for key in STRATEGY_KEYS)
    if abs(total - 1.0) > 1e-9:
        first_bad = next(
            key for key in STRATEGY_KEYS
            if not (0.0 <= float(ratios[key]) <= 1.0)
        ) if any(not (0.0 <= float(ratios[key]) <= 1.0) for key in STRATEGY_KEYS) else "strategy_ratios"
        raise VerificationError(
            "WEIGHT_SUM_INVALID",
            f"三类采样占比之和为 {total:.12f}，必须等于 1（容差 1e-9）；首个相关字段为 {first_bad}",
            field="strategy_ratios",
            location="sampling_config",
            exit_code=2,
        )

    depth = cfg["max_depth"]
    if not isinstance(depth, int) or isinstance(depth, bool) or not (1 <= depth <= 8):
        raise VerificationError(
            "DEPTH_OUT_OF_RANGE",
            f"追踪深度 max_depth={depth!r} 超出允许范围 [1,8]",
            field="max_depth",
            location="sampling_config",
            exit_code=3,
        )

    for field in ("width", "height", "rounds", "samples_per_round", "reference_samples", "caustic_layers", "caustic_reference_layers"):
        value = cfg.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise VerificationError(
                "SCENE_SCHEMA_INVALID",
                f"配置字段 {field} 必须是正整数，实际为 {value!r}",
                field=field,
                location="sampling_config",
                exit_code=6,
            )
    if cfg["width"] > 256 or cfg["height"] > 256:
        raise VerificationError(
            "SCENE_SCHEMA_INVALID",
            "默认核验分辨率不得超过 256x256，以保证本机可重复运行",
            field="width/height",
            location="sampling_config",
            exit_code=6,
        )
    if not (0.0 < float(cfg["caustic_threshold_quantile"]) < 1.0):
        raise VerificationError(
            "SCENE_SCHEMA_INVALID",
            "caustic_threshold_quantile 必须位于 (0,1)",
            field="caustic_threshold_quantile",
            location="sampling_config",
            exit_code=6,
        )
    if not cfg["convergence_budgets"] or any(b <= 0 for b in cfg["convergence_budgets"]):
        raise VerificationError(
            "SCENE_SCHEMA_INVALID",
            "convergence_budgets 必须是非空正整数列表",
            field="convergence_budgets",
            location="sampling_config",
            exit_code=6,
        )
    return cfg


def validate_scene_references(scene: dict[str, Any]) -> None:
    if not isinstance(scene, dict):
        raise VerificationError("SCENE_SCHEMA_INVALID", "场景根节点必须是对象", field="scene")
    materials = scene.get("materials")
    if not isinstance(materials, dict) or not materials:
        raise VerificationError("SCENE_SCHEMA_INVALID", "场景缺少 materials 对象", field="materials", location="scene")
    lights = scene.get("lights")
    if not isinstance(lights, list) or not lights:
        raise VerificationError("MISSING_LIGHT", "场景至少需要一个光源", field="lights", location="scene")
    light_ids: set[str] = set()
    for index, light in enumerate(lights):
        if not isinstance(light, dict) or not light.get("id"):
            raise VerificationError(
                "MISSING_LIGHT", f"第 {index} 个光源缺少 id", field=f"lights[{index}].id", location="light", exit_code=4
            )
        light_id = str(light["id"])
        if light_id in light_ids:
            raise VerificationError(
                "MISSING_LIGHT", f"光源 id 重复: {light_id}", field=f"lights[{index}].id", location="light", exit_code=4
            )
        light_ids.add(light_id)
        if light.get("type") not in {"area", "sphere"}:
            raise VerificationError(
                "MISSING_LIGHT",
                f"光源 {light_id} 的 type={light.get('type')!r} 不受支持",
                field=f"lights[{index}].type",
                location=f"light:{light_id}",
                exit_code=4,
            )

    primitives = scene.get("primitives")
    if not isinstance(primitives, list) or not primitives:
        raise VerificationError("SCENE_SCHEMA_INVALID", "场景缺少 primitives 列表", field="primitives")
    primitive_ids: set[str] = set()
    for index, primitive in enumerate(primitives):
        if not isinstance(primitive, dict) or not primitive.get("id"):
            raise VerificationError(
                "SCENE_SCHEMA_INVALID", f"第 {index} 个基元缺少 id", field=f"primitives[{index}].id", location="primitive"
            )
        pid = str(primitive["id"])
        if pid in primitive_ids:
            raise VerificationError(
                "SCENE_SCHEMA_INVALID", f"基元 id 重复: {pid}", field=f"primitives[{index}].id", location=f"primitive:{pid}"
            )
        primitive_ids.add(pid)
        material_name = primitive.get("material")
        if material_name not in materials:
            raise VerificationError(
                "MISSING_MATERIAL",
                f"基元 {pid} 引用了不存在的材质 {material_name!r}；已有材质: {sorted(materials)}",
                field=f"primitives[{index}].material",
                location=f"primitive:{pid}",
                exit_code=5,
            )
        kind = primitive.get("kind")
        if kind not in {"triangle_mesh", "quad", "heightfield", "sphere"}:
            raise VerificationError(
                "SCENE_SCHEMA_INVALID",
                f"基元 {pid} 的 kind={kind!r} 不受支持",
                field=f"primitives[{index}].kind",
                location=f"primitive:{pid}",
            )

    cameras = scene.get("cameras")
    if not isinstance(cameras, list) or not cameras:
        raise VerificationError("SCENE_SCHEMA_INVALID", "场景缺少 cameras 列表", field="cameras")
    for index, camera in enumerate(cameras):
        cid = camera.get("id", f"cameras[{index}]")
        for required in ("position", "target"):
            value = camera.get(required)
            if not (isinstance(value, list) and len(value) == 3 and all(_is_number(v) for v in value)):
                raise VerificationError(
                    "SCENE_SCHEMA_INVALID",
                    f"视角 {cid} 的 {required} 必须是三维数值数组",
                    field=f"cameras[{index}].{required}",
                    location=f"camera:{cid}",
                )
        if not _is_number(camera.get("fov_deg", 50)) or not (5 <= float(camera.get("fov_deg", 50)) <= 120):
            raise VerificationError(
                "SCENE_SCHEMA_INVALID",
                f"视角 {cid} 的 fov_deg 越界",
                field=f"cameras[{index}].fov_deg",
                location=f"camera:{cid}",
            )

    for index, family in enumerate(scene.get("caustic_families", []) or []):
        cid = family.get("id", f"caustic[{index}]")
        if family.get("light_id") not in light_ids:
            raise VerificationError(
                "MISSING_LIGHT",
                f"焦散族 {cid} 引用不存在的光源 {family.get('light_id')!r}",
                field=f"caustic_families[{index}].light_id",
                location=f"caustic:{cid}",
                exit_code=4,
            )
        for ref_field in ("optical_primitive_id", "receiver_primitive_id"):
            if family.get(ref_field) not in primitive_ids:
                raise VerificationError(
                    "SCENE_SCHEMA_INVALID",
                    f"焦散族 {cid} 引用不存在的基元 {family.get(ref_field)!r}",
                    field=f"caustic_families[{index}].{ref_field}",
                    location=f"caustic:{cid}",
                    exit_code=6,
                )
