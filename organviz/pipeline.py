"""流水线编排：逐步骤计算可见性、着色、轮廓、遮挡，并写出报告."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import numpy as np

from .contour import organ_contour
from .model import Sample, ancestors, validate_hierarchy
from .occlusion import find_inconsistencies, occlusion_table
from .render import Camera, render_scene
from .steps import diff_step, render_candidates, step_state_table

FAR_OFFSET = 1.0e6  # 参考视图切面：足够远，等价于不裁剪


def write_ppm(path: str, img: np.ndarray) -> None:
    arr = (np.clip(img, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    h, w = arr.shape[:2]
    with open(path, "wb") as fh:
        fh.write(f"P6 {w} {h} 255\n".encode())
        fh.write(arr.tobytes())


def draw_line(img: np.ndarray, p0, p1, color) -> None:
    n = int(max(abs(p1[0] - p0[0]), abs(p1[1] - p0[1]))) + 1
    if n <= 0:
        return
    xs = np.linspace(p0[0], p1[0], n + 1)
    ys = np.linspace(p0[1], p1[1], n + 1)
    h, w = img.shape[:2]
    for x, y in zip(xs, ys):
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < w and 0 <= yi < h:
            img[yi, xi] = color


def contour_overlay(image: np.ndarray, contours: dict, camera: Camera) -> np.ndarray:
    out = image.copy()
    for oid, cr in sorted(contours.items()):
        for loop in cr.loops:
            px, py, _ = camera.project(loop)
            pts = list(zip(px, py))
            for i in range(len(pts) - 1):
                draw_line(out, pts[i], pts[i + 1], (1.0, 0.1, 0.1))
        for chain in cr.broken:
            px, py, _ = camera.project(chain)
            pts = list(zip(px, py))
            for i in range(len(pts) - 1):
                draw_line(out, pts[i], pts[i + 1], (0.2, 0.4, 1.0))
        for g0, g1 in cr.gaps:
            px, py, _ = camera.project(np.array([g0, g1]))
            draw_line(out, (px[0], py[0]), (px[1], py[1]), (0.1, 0.9, 0.2))
    return out


@dataclass
class StepResult:
    index: int
    name: str
    camera: Camera
    plane_offset: float
    candidates: set
    renders: dict
    comp: object
    contours: dict
    pairs: list
    diff: object


@dataclass
class PipelineResult:
    sample: Sample
    hier_errors: list
    table: list
    steps: list = field(default_factory=list)
    ref_pairs: list = field(default_factory=list)
    inconsistencies: list = field(default_factory=list)


def reference_view(sample: Sample):
    """未切开参考视图：全部合法器官、切面足够远，用于遮挡-层级一致性判定."""
    camera = Camera.from_config(sample.cameras[0], sample.resolution)
    candidates = {oid for oid in sample.organs
                  if ancestors(sample.organs, oid) is not None}
    renders, _ = render_scene(sample, candidates, camera, FAR_OFFSET)
    pairs = occlusion_table(renders)
    return pairs, find_inconsistencies(sample, pairs)


def run_step(sample: Sample, i: int) -> StepResult:
    step = sample.steps[i]
    camera = Camera.from_config(sample.cameras[step.get("camera", 0)], sample.resolution)
    plane_offset = float(step.get("plane_offset", sample.plane_offset))
    candidates = render_candidates(sample, i)
    renders, comp = render_scene(sample, candidates, camera, plane_offset)
    contours = {oid: organ_contour(sample.organs[oid], sample.plane_normal, plane_offset)
                for oid in sorted(candidates)}
    pairs = occlusion_table(renders)
    pixels = {oid: r.pixel_count for oid, r in renders.items()}
    diff = diff_step(sample, i, pixels)
    return StepResult(i, step.get("name", f"step{i}"), camera, plane_offset,
                      candidates, renders, comp, contours, pairs, diff)


def run_pipeline(sample: Sample) -> PipelineResult:
    result = PipelineResult(
        sample=sample,
        hier_errors=validate_hierarchy(sample.organs),
        table=step_state_table(sample),
    )
    for i in range(len(sample.steps)):
        result.steps.append(run_step(sample, i))
    result.ref_pairs, result.inconsistencies = reference_view(sample)
    return result


def step_to_json(sr: StepResult) -> dict:
    return {
        "step": sr.index,
        "name": sr.name,
        "camera": sr.camera.name,
        "plane_offset": sr.plane_offset,
        "candidates": sorted(sr.candidates),
        "expected": sorted(sr.diff.expected),
        "actual": sorted(sr.diff.actual),
        "missing": [[oid, reason] for oid, reason in sr.diff.missing],
        "extra": [[oid, reason] for oid, reason in sr.diff.extra],
        "organs": {str(oid): {
            "pixels": sr.renders[oid].pixel_count,
            "front_ratio": round(sr.renders[oid].front_ratio, 4),
            "backface_culled": sr.renders[oid].back_faces,
            "plane_clipped_tris": sr.renders[oid].plane_clipped,
        } for oid in sorted(sr.renders)},
        "contours": {str(oid): {
            "segments": int(len(cr.segments)),
            "loops": len(cr.loops),
            "closed": cr.closed,
            "gaps": [[g0.tolist(), g1.tolist()] for g0, g1 in cr.gaps],
        } for oid, cr in sorted(sr.contours.items())},
        "occlusion": [{"front": p.front, "back": p.back, "pixels": p.pixels,
                       "area_ratio": round(p.area_ratio, 4)} for p in sr.pairs],
    }


def write_report(result: PipelineResult, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    doc = {
        "seed": result.sample.seed,
        "resolution": result.sample.resolution,
        "hier_errors": [{"code": e.code, "organ": e.organ, "reason": e.reason}
                        for e in result.hier_errors],
        "step_state_table": result.table,
        "steps": [step_to_json(sr) for sr in result.steps],
        "reference_occlusion": [
            {"front": p.front, "back": p.back, "pixels": p.pixels,
             "area_ratio": round(p.area_ratio, 4)} for p in result.ref_pairs],
        "inconsistencies": [
            {"kind": x.kind, "a": x.organ_a, "b": x.organ_b, "evidence": x.evidence}
            for x in result.inconsistencies],
    }
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    for sr in result.steps:
        write_ppm(os.path.join(out_dir, f"step{sr.index}_shaded.ppm"), sr.comp.image)
        overlay = contour_overlay(sr.comp.image, sr.contours, sr.camera)
        write_ppm(os.path.join(out_dir, f"step{sr.index}_contour.ppm"), overlay)
        for oid, r in sorted(sr.renders.items()):
            write_ppm(os.path.join(out_dir, f"step{sr.index}_organ{oid}.ppm"), r.color)
