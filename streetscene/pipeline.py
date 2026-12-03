"""Single-input orchestration and deterministic artifact writing."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .builder import build_blocks_document, build_scene
from .consistency import check_adjacent_views
from .coverage import build_coverage_report
from .palette import palette_report
from .parser import ParseResult, parse_file
from .png import write_rgb_png
from .reference import (
    reference_blocks_document,
    verify_reference,
)
from .renderer import (
    depth_metadata,
    make_camera,
    object_id_catalog_file,
    render_view,
)


def run_pipeline(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    seed: int,
    view_order: list[str],
    width: int,
    height: int,
    fov_deg: float,
    near_clip_m: float,
    far_clip_m: float,
    depth_threshold_m: float,
    min_region_pixels: int,
    truth_path: str | Path | None = None,
    scene_config: dict[str, float] | None = None,
) -> dict[str, Any]:
    input_path = Path(input_path)
    output_dir = Path(output_dir)
    parse_result = parse_file(input_path, seed)
    build_result = build_scene(parse_result, seed=seed, config=scene_config)
    cameras = {
        view: make_camera(
            view,
            build_result.scene,
            width=width,
            height=height,
            fov_deg=fov_deg,
            near_clip_m=near_clip_m,
            far_clip_m=far_clip_m,
        )
        for view in view_order
    }
    outputs = {view: render_view(build_result.scene, cameras[view]) for view in view_order}
    consistency = check_adjacent_views(
        outputs,
        cameras,
        view_order,
        scene=build_result.scene,
        threshold_m=depth_threshold_m,
        min_region_pixels=min_region_pixels,
    )
    truth = _read_truth(truth_path) if truth_path is not None else None
    coverage = build_coverage_report(parse_result, build_result, truth=truth)
    reference_check = verify_reference(
        parse_result,
        build_result,
        consistency,
        outputs,
        cameras,
        view_order,
        seed=seed,
        config=scene_config,
        absolute_tolerance_m=1e-5,
        threshold_m=depth_threshold_m,
        min_region_pixels=min_region_pixels,
    )
    _write_artifacts(
        parse_result,
        build_result,
        outputs,
        cameras,
        consistency,
        coverage,
        reference_check,
        output_dir,
        seed=seed,
        view_order=view_order,
        near_clip_m=near_clip_m,
        far_clip_m=far_clip_m,
        truth_path=Path(truth_path) if truth_path is not None else None,
    )
    report = {
        "schema_version": "1.0",
        "sample_id": parse_result.sample_id,
        "source_path": str(input_path),
        "seed": seed,
        "status": "success",
        "view_order": list(view_order),
        "resolution": {"width": width, "height": height},
        "fov_deg": fov_deg,
        "near_clip_m": near_clip_m,
        "far_clip_m": far_clip_m,
        "depth_threshold_m": depth_threshold_m,
        "scene_fingerprint": build_result.scene["scene_fingerprint"],
        "stats": {
            "buildings": len(build_result.blocks),
            "ground_zones": len(build_result.ground_zones),
            "conflicts": len(parse_result.conflicts),
            "ambiguities": len(parse_result.ambiguities),
            "parse_warnings": len(parse_result.warnings),
            "collision_resolutions": len(build_result.collision_resolutions),
        },
        "multi_view_consistency": consistency.report["summary"],
        "coverage": coverage["summary"],
        "truth_validation": {
            "available": truth is not None,
            "passed": None if truth is None else coverage["truth_validation"]["passed"],
            "truth_path": None if truth_path is None else str(truth_path),
        },
        "reference_verification": {
            "passed": reference_check.report["passed"],
            "all_views_depth_match": reference_check.report["all_views_depth_match"],
            "max_abs_depth_difference_m": reference_check.report["max_abs_depth_difference_m"],
            "multiview_region_iou": reference_check.report["multiview_conflict_region_agreement"]["aggregate_iou"],
        },
        "artifacts": {
            "space_elements": "space_elements.json",
            "conflicts": "conflicts.json",
            "scene": "scene.json",
            "blocks": "blocks.json",
            "cameras": "views/cameras.json",
            "depth_metadata": "depth_metadata.json",
            "multi_view_consistency": "consistency.json",
            "coverage": "coverage.json",
            "truth_validation": "truth_validation.json",
            "reference_report": "reference_report.json",
            "reference_blocks": "reference_blocks.json",
            "palette": "views/palette.json",
        },
        "parse_warnings": list(parse_result.warnings),
    }
    _write_json(output_dir / "report.json", report)
    _write_json(output_dir / "run_report.json", report)
    return report


def _write_artifacts(
    parse_result: ParseResult,
    build_result: Any,
    outputs: dict[str, Any],
    cameras: dict[str, dict[str, Any]],
    consistency: Any,
    coverage: dict[str, Any],
    reference_check: Any,
    output_dir: Path,
    *,
    seed: int,
    view_order: list[str],
    near_clip_m: float,
    far_clip_m: float,
    truth_path: Path | None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    views_dir = output_dir / "views"
    consistency_dir = output_dir / "consistency"
    reference_dir = output_dir / "reference"
    for directory in (views_dir, consistency_dir, reference_dir):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True, exist_ok=True)
    (reference_dir / "depth").mkdir(parents=True, exist_ok=True)
    (reference_dir / "masks").mkdir(parents=True, exist_ok=True)

    elements_doc = parse_result.to_dict()
    _write_json(output_dir / "space_elements.json", elements_doc)
    _write_json(output_dir / "elements.json", elements_doc)
    _write_json(
        output_dir / "conflicts.json",
        {
            "schema_version": "1.0",
            "sample_id": parse_result.sample_id,
            "conflicts": [conflict.to_dict() for conflict in parse_result.conflicts],
            "ambiguities": list(parse_result.ambiguities),
            "selection_policy": (
                "互斥区间/走向保留全部来源侧；按固定 seed 的 SHA-256 稳定分数选择一侧，"
                "再在选中区间内独立采样具体体块值。"
            ),
        },
    )
    _write_json(output_dir / "scene.json", build_result.scene)
    blocks_doc = build_blocks_document(build_result)
    _write_json(output_dir / "blocks.json", blocks_doc)
    _write_json(output_dir / "block_parameters.json", blocks_doc)
    _write_json(output_dir / "scene_representation.json", build_result.scene)
    _write_json(output_dir / "ground_zones.json", {
        "schema_version": "1.0",
        "ground_zones": build_result.ground_zones,
    })
    palette = palette_report()
    _write_json(views_dir / "palette.json", palette)
    _write_json(output_dir / "material_palette.json", palette)
    _write_json(views_dir / "object_catalog.json", object_id_catalog_file(build_result.scene))
    cameras_doc = {
        "schema_version": "1.0",
        "scene_fingerprint": build_result.scene["scene_fingerprint"],
        "view_order": list(view_order),
        "cameras": cameras,
        "replay_note": (
            "每个 camera.json 均含完整内外参、FOV、画幅、裁剪面与渲染配方；"
            "可直接使用 renderer.render_view(scene, camera) 重放，无需重新生成体块。"
        ),
    }
    _write_json(views_dir / "cameras.json", cameras_doc)
    _write_json(output_dir / "view_records.json", cameras_doc)
    _write_json(views_dir / "index.json", {
        "schema_version": "1.0",
        "view_order": list(view_order),
        "views": {
            view: {
                "camera_record": f"{view}/camera.json",
                "color": f"{view}/color.png",
                "depth": f"{view}/depth.npy",
                "valid_mask": f"{view}/valid_mask.npy",
                "object_id": f"{view}/object_id.npy",
                "material_id": f"{view}/material_id.npy",
                "depth_metadata": f"{view}/depth_metadata.json",
            }
            for view in view_order
        },
    })

    all_depth_metadata = []
    for view in view_order:
        view_dir = views_dir / view
        view_dir.mkdir(parents=True, exist_ok=True)
        output = outputs[view]
        camera = cameras[view]
        _write_json(view_dir / "camera.json", camera)
        write_rgb_png(view_dir / "color.png", output.color_rgb)
        np.save(view_dir / "depth.npy", output.depth_m.astype(np.float32))
        np.save(view_dir / "valid_mask.npy", output.valid_mask.astype(bool))
        np.save(view_dir / "object_id.npy", output.object_id.astype(np.int32))
        np.save(view_dir / "material_id.npy", output.material_id.astype(np.int16))
        metadata = depth_metadata(camera, output)
        _write_json(view_dir / "depth_metadata.json", metadata)
        all_depth_metadata.append(metadata)
    _write_json(
        output_dir / "depth_metadata.json",
        {
            "schema_version": "1.0",
            "depth_unit": "metre",
            "near_clip_m": near_clip_m,
            "far_clip_m": far_clip_m,
            "semantics": "camera-space z distance along camera forward axis",
            "background_value": far_clip_m,
            "views": all_depth_metadata,
        },
    )

    consistency_report = consistency.report
    for pair in consistency_report["pairs"]:
        for direction in pair["directions"]:
            artifacts = direction["artifacts"]
            for key, filename in list(artifacts.items()):
                artifacts[key] = f"consistency/{filename}"
    for pair in consistency.pairs:
        for direction in pair.directions.values():
            _np_save(consistency_dir / f"{direction.report['direction_id']}_coverage_mask.npy", direction.coverage_mask)
            _np_save(consistency_dir / f"{direction.report['direction_id']}_mismatch_mask.npy", direction.mismatch_mask)
            _np_save(consistency_dir / f"{direction.report['direction_id']}_region_mask.npy", direction.region_mask)
            _np_save(
                consistency_dir / f"{direction.report['direction_id']}_target_source_object_id.npy",
                direction.target_source_object,
            )
            _np_save(
                consistency_dir / f"{direction.report['direction_id']}_depth_error_m.npy",
                direction.depth_error,
            )
    _write_json(output_dir / "consistency.json", consistency_report)
    _write_json(output_dir / "consistency_report.json", consistency_report)

    _write_json(output_dir / "coverage.json", coverage)
    _write_json(output_dir / "coverage_report.json", coverage)
    truth_doc = coverage.get("truth_validation")
    _write_json(
        output_dir / "truth_validation.json",
        {
            "schema_version": "1.0",
            "available": truth_doc is not None,
            "truth_path": None if truth_path is None else str(truth_path),
            "validation": truth_doc,
        },
    )

    reference_doc = reference_blocks_document(reference_check.reference, seed)
    _write_json(output_dir / "reference_blocks.json", reference_doc)
    _write_json(reference_dir / "cameras.json", {
        "schema_version": "1.0",
        "cameras": cameras,
        "note": "参考渲染复用同一视角记录，以保证逐像素可比。",
    })
    reference_report = reference_check.report
    for view in view_order:
        output = reference_check.reference_outputs[view]
        np.save(reference_dir / "depth" / f"{view}.npy", output.depth_m.astype(np.float32))
        np.save(reference_dir / "depth" / f"{view}_valid_mask.npy", output.valid_mask.astype(bool))
        np.save(reference_dir / "depth" / f"{view}_object_id.npy", output.object_id.astype(np.int32))
        np.save(reference_dir / "masks" / f"{view}_direct_mismatch_mask.npy", reference_check.direct_mismatch_masks[view])
    _write_json(output_dir / "reference_report.json", reference_report)
    _write_json(reference_dir / "consistency.json", reference_report["reference_consistency_report"])


def _read_truth(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_json_safe(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def _np_save(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, np.asarray(array))

