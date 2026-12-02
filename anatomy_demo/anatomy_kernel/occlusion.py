"""Screen-space occlusion ratios via fixed-density ray sampling."""

from dataclasses import dataclass, asdict
from typing import Any

from .clipping import Plane
from .geometry import (
    Vec3,
    mesh_bbox,
    sample_polygon_in_plane,
    sample_rect_face,
    segment_hits_mesh,
    vnorm,
    vsub,
    vdot,
)
from .model import Hierarchy
from .state import OrgState


@dataclass
class PairRecord:
    key: str
    occluder: str
    target: str
    ratio: float
    sampled: int
    blocked: int
    conflict: bool
    depth_occluder: float
    depth_target: float
    sample_sources: dict[str, int]

    def to_report(self) -> dict[str, Any]:
        data = asdict(self)
        data["ratio"] = round(self.ratio, 6)
        data["depth_occluder"] = round(self.depth_occluder, 6)
        data["depth_target"] = round(self.depth_target, 6)
        return data


def view_direction(hier: Hierarchy) -> Vec3:
    """Unit direction pointing from the scene center toward the eye."""
    centers = []
    for organ in hier.organs.values():
        lo, hi = organ.bbox
        centers.append(
            ((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0, (lo[2] + hi[2]) / 2.0)
        )
    scene_center = tuple(
        sum(c[i] for c in centers) / len(centers) for i in range(3)
    )
    return vnorm(vsub(hier.viewpoint, scene_center))


def organ_front_depth(organ_bbox, direction: Vec3) -> float:
    """Max projection of the AABB corners along the eye direction.

    Larger values mean the organ's nearest extent is closer to the observer.
    """
    lo, hi = organ_bbox
    corners = [
        (lo[0], lo[1], lo[2]),
        (hi[0], lo[1], lo[2]),
        (lo[0], hi[1], lo[2]),
        (hi[0], hi[1], lo[2]),
        (lo[0], lo[1], hi[2]),
        (hi[0], lo[1], hi[2]),
        (lo[0], hi[1], hi[2]),
        (hi[0], hi[1], hi[2]),
    ]
    return max(vdot(corner, direction) for corner in corners)


def observer_face(bbox, eye: Vec3) -> tuple[int, int]:
    """Return (axis, side) of the AABB face facing the observation point."""
    lo, hi = bbox
    center = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
    axis = max(range(3), key=lambda i: abs(eye[i] - center[i]))
    side = 1 if eye[axis] >= center[axis] else -1
    return axis, side


def collect_target_samples(
    hier: Hierarchy,
    target_id: str,
    clip_result: dict[str, Any] | None,
    step: float,
) -> tuple[list[Vec3], dict[str, int]]:
    """Samples on the target's observer-facing AABB face plus section polygons."""
    organ = hier.organs[target_id]
    axis, side = observer_face(organ.bbox, hier.viewpoint)
    face_samples = sample_rect_face(organ.bbox, axis, side, step)
    samples = list(face_samples)
    sources = {"bbox_face": len(face_samples), "section_polygon": 0}
    if clip_result and clip_result.get("target") == target_id:
        plane_report = clip_result.get("plane") or {}
        normal = tuple(plane_report.get("normal", (0.0, 0.0, 1.0)))
        offset = float(plane_report.get("offset", 0.0))
        plane: Plane = (normal, offset)
        section_count = 0
        for section in clip_result.get("sections", []):
            loop = [tuple(p) for p in section.get("points", [])]
            if len(loop) >= 3:
                section_samples = sample_polygon_in_plane(loop, plane, step)
                samples.extend(section_samples)
                section_count += len(section_samples)
        sources["section_polygon"] = section_count
    return samples, sources


def evaluate_pair(
    hier: Hierarchy,
    state_a: OrgState,
    state_b: OrgState,
    clip_result: dict[str, Any] | None,
    step: float,
    threshold: float,
    direction: Vec3 | None = None,
) -> PairRecord | None:
    if not state_a.visible or not state_b.visible:
        return None
    direction = direction or view_direction(hier)
    depth_a = organ_front_depth(hier.organs[state_a.id].bbox, direction)
    depth_b = organ_front_depth(hier.organs[state_b.id].bbox, direction)
    if depth_a >= depth_b:
        occluder_state, target_state = state_a, state_b
        depth_occ, depth_tgt = depth_a, depth_b
    else:
        occluder_state, target_state = state_b, state_a
        depth_occ, depth_tgt = depth_b, depth_a

    samples, sources = collect_target_samples(
        hier, target_state.id, clip_result, step
    )
    occluder_mesh = hier.organs[occluder_state.id].mesh
    blocked = 0
    for sample in samples:
        if segment_hits_mesh(sample, hier.viewpoint, occluder_mesh):
            blocked += 1
    sampled = len(samples)
    ratio = blocked / sampled if sampled else 0.0
    a, b = sorted((state_a.id, state_b.id))
    return PairRecord(
        key=f"{a}|{b}",
        occluder=occluder_state.id,
        target=target_state.id,
        ratio=ratio,
        sampled=sampled,
        blocked=blocked,
        conflict=ratio > threshold + 1e-12,
        depth_occluder=depth_occ,
        depth_target=depth_tgt,
        sample_sources=sources,
    )


def compute_all_pairs(
    hier: Hierarchy,
    states: dict[str, OrgState],
    clip_result: dict[str, Any] | None,
) -> list[PairRecord]:
    visible_ids = [oid for oid in hier.order if states[oid].visible]
    direction = view_direction(hier)
    pairs: list[PairRecord] = []
    for index, id_a in enumerate(visible_ids):
        for id_b in visible_ids[index + 1 :]:
            record = evaluate_pair(
                hier,
                states[id_a],
                states[id_b],
                clip_result,
                hier.sample_step,
                hier.conflict_threshold,
                direction,
            )
            if record is not None:
                pairs.append(record)
    pairs.sort(key=lambda p: (-p.depth_occluder, -p.ratio, p.key))
    return pairs


def pair_key(id_a: str, id_b: str) -> str:
    a, b = sorted((id_a, id_b))
    return f"{a}|{b}"


def mesh_size(hier: Hierarchy, organ_id: str) -> float:
    lo, hi = mesh_bbox(hier.organs[organ_id].mesh)
    return max(hi[i] - lo[i] for i in range(3))
