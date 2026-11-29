"""图像、掩码和生成样本工作区读取与校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, UnidentifiedImageError

from .models import LIGHT_NAMES, LoadedWorkspace, ValidationIssue


class InputValidationError(ValueError):
    def __init__(self, issues: Iterable[ValidationIssue] | str):
        if isinstance(issues, str):
            self.issues = [ValidationIssue("input_error", issues)]
        else:
            self.issues = list(issues)
        message = "；".join(issue.message for issue in self.issues)
        super().__init__(message)


def read_rgb_image(path: str | Path) -> np.ndarray:
    path = Path(path)
    if not path.exists():
        raise InputValidationError(f"缺少图像文件：{path}")
    try:
        with Image.open(path) as image:
            return np.asarray(image.convert("RGB"), dtype=np.uint8).copy()
    except (UnidentifiedImageError, OSError) as exc:
        raise InputValidationError(f"无法读取图像 {path.name}：{exc}") from exc


def read_mask(path: str | Path) -> np.ndarray:
    path = Path(path)
    if not path.exists():
        raise InputValidationError(f"缺少掩码文件：{path}")
    try:
        with Image.open(path) as image:
            return np.asarray(image.convert("L"), dtype=np.uint8).copy()
    except (UnidentifiedImageError, OSError) as exc:
        raise InputValidationError(f"无法读取掩码 {path.name}：{exc}") from exc


def load_light_bundle(
    paths: dict[str, str | Path],
    object_mask_path: str | Path | None = None,
    region_mask_path: str | Path | None = None,
) -> tuple[dict[str, np.ndarray], np.ndarray | None, np.ndarray | None]:
    missing = [name for name in LIGHT_NAMES if name not in paths or not Path(paths[name]).exists()]
    if missing:
        labels = {"warm": "暖光", "cool": "冷光", "neutral": "中性光"}
        raise InputValidationError(
            "缺失光源图：" + "、".join(f"{labels[name]}({paths.get(name, '未选择')})" for name in missing)
        )
    images = {name: read_rgb_image(paths[name]) for name in LIGHT_NAMES}
    shapes = {image.shape[:2] for image in images.values()}
    if len(shapes) != 1:
        details = "；".join(f"{name}={image.shape[1]}×{image.shape[0]}" for name, image in images.items())
        raise InputValidationError("三种光源图像尺寸不一致：" + details)
    shape = next(iter(shapes))

    object_mask = None
    region_mask = None
    if object_mask_path is not None:
        object_mask = read_mask(object_mask_path) > 127
        if object_mask.shape != shape:
            raise InputValidationError(
                f"器型掩码与图像尺寸不符：掩码 {object_mask.shape[1]}×{object_mask.shape[0]}，"
                f"图像 {shape[1]}×{shape[0]}。"
            )
    if region_mask_path is not None:
        region_mask = read_mask(region_mask_path)
        if region_mask.shape != shape:
            raise InputValidationError(
                f"釉色分区掩码与图像尺寸不符：掩码 {region_mask.shape[1]}×{region_mask.shape[0]}，"
                f"图像 {shape[1]}×{shape[0]}。"
            )
    return images, object_mask, region_mask


def validate_sample_inputs(
    images: dict[str, np.ndarray],
    object_mask: np.ndarray,
    region_mask: np.ndarray,
    recipes: dict[int, np.ndarray],
    require_all_regions: bool = True,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for name in LIGHT_NAMES:
        if name not in images:
            issues.append(ValidationIssue("missing_light", f"缺少{name}光源图。"))
    if issues:
        return issues
    shape = images[LIGHT_NAMES[0]].shape[:2]
    for name in LIGHT_NAMES:
        if images[name].shape[:2] != shape:
            issues.append(ValidationIssue("image_shape", f"{name} 光源图像尺寸不一致。"))
    if object_mask.shape[:2] != shape:
        issues.append(
            ValidationIssue(
                "object_mask_shape",
                f"器型掩码与图像尺寸不符：{object_mask.shape[1]}×{object_mask.shape[0]} 对 {shape[1]}×{shape[0]}。",
            )
        )
    if region_mask.shape[:2] != shape:
        issues.append(
            ValidationIssue(
                "region_mask_shape",
                f"釉色分区掩码与图像尺寸不符：{region_mask.shape[1]}×{region_mask.shape[0]} 对 {shape[1]}×{shape[0]}。",
            )
        )
    if issues:
        return issues
    glaze = region_mask > 0
    outside = glaze & ~object_mask.astype(bool)
    if np.any(outside):
        issues.append(
            ValidationIssue(
                "region_outside_object",
                f"釉色分区掩码有 {int(outside.sum())} 个像素落在器型掩码之外，分析时会被忽略。",
                "warning",
            )
        )
    region_ids = sorted(int(v) for v in np.unique(region_mask) if int(v) > 0)
    if not region_ids:
        issues.append(ValidationIssue("empty_regions", "釉色分区掩码没有非零分区。"))
    if require_all_regions:
        missing = [rid for rid in region_ids if rid not in recipes]
        if missing:
            issues.append(
                ValidationIssue("missing_recipe", "缺少分区配方参考色：" + "、".join(map(str, missing)))
            )
    return issues


def load_generated_workspace(root: str | Path) -> LoadedWorkspace:
    root = Path(root)
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise InputValidationError(f"工作区缺少 manifest.json：{root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InputValidationError(f"manifest.json 无法解析：{exc}") from exc
    images = {
        name: read_rgb_image(root / "images" / f"{name}.png") for name in LIGHT_NAMES
    }
    object_mask = read_mask(root / "masks" / "object_mask.png") > 127
    region_mask = read_mask(root / "masks" / "glaze_region_mask.png")
    region_rows = manifest.get("regions", [])
    recipes = {
        int(row["id"]): np.asarray(row["design_lab"], dtype=np.float64) for row in region_rows
    }
    names = {int(row["id"]): str(row.get("name", f"分区 {row['id']}")) for row in region_rows}
    issues = validate_sample_inputs(images, object_mask, region_mask, recipes)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise InputValidationError(errors)
    return LoadedWorkspace(
        sample_id=str(manifest.get("sample_id", root.name)),
        seed=int(manifest.get("seed", 0)),
        images=images,
        object_mask=object_mask,
        region_mask=region_mask,
        recipes=recipes,
        region_names=names,
        manifest=manifest,
        root=root,
    )


def load_manifest_regions(path: str | Path) -> list[dict[str, object]]:
    path = Path(path)
    if not path.exists():
        raise InputValidationError(f"缺少分区配置：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise InputValidationError("分区配置必须是 JSON 数组。")
    return data

