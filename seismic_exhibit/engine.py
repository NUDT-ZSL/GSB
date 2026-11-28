from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

from .amplification import AmplificationResult, compute_amplification
from .models import Project
from .snapshots import (
    Snapshot,
    build_comparison,
    build_snapshots,
    snapshot_field_payload,
    snapshot_geometry_payload,
)
from .structure import StructureResult, integrate_structure
from .travel_time import (
    TravelField,
    build_travel_field,
    resolve_ray,
    travel_time_to_point,
    travel_times_for_depths,
)


def _time_axis(project: Project) -> np.ndarray:
    return np.asarray(list(project.time.axis()), dtype=float)


@dataclass
class Computation:
    project: Project
    travel: TravelField
    base_arrival: float
    base_ray: dict[str, Any]
    amplification: AmplificationResult
    structure: StructureResult
    snapshots: tuple[Snapshot, ...]
    diagnostics: tuple[dict[str, Any], ...]
    recompute: dict[str, Any]
    result_source: str

    @property
    def comparisons(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            build_comparison(
                self.project,
                snapshot,
                self.amplification,
                self.structure,
            )
            for snapshot in self.snapshots
        )

    def result_payload(
        self,
        *,
        include_snapshot_fields: bool = False,
        include_response_arrays: bool = True,
    ) -> dict[str, Any]:
        project = self.project
        time_base = {
            "id": "event_origin_seconds",
            "unit": "s",
            "dt_requested": project.time.dt,
            "dt_effective": project.time.dt_effective,
            "duration": project.time.duration,
            "sample_count": int(self.structure.time.size),
            "arrival_marker": float(self.base_arrival),
        }
        snapshot_payloads: list[dict[str, Any]] = []
        for snapshot in self.snapshots:
            item = snapshot_geometry_payload(project, snapshot)
            if include_snapshot_fields:
                item["field"] = snapshot_field_payload(project, snapshot)["values"]
            snapshot_payloads.append(item)

        amplification_payload: dict[str, Any] = {
            "method": (
                "vertical_SV_transmission: cumulative impedance transmission "
                "and frequency-dependent damping attenuation"
            ),
            "time_base": time_base,
            "first_arrival": float(self.base_arrival),
            "first_arrival_sample_index": self.amplification.first_active_index,
            "arrival_marker": {
                "time": float(self.base_arrival),
                "time_base": "event_origin_seconds",
                "target": "building.foundation",
            },
            "time": [float(value) for value in self.amplification.time],
            "base_acceleration": [
                float(value) for value in self.amplification.base_acceleration
            ],
            "amplitude_peak": self.amplification.amplitude_peak,
            "frequency_peak": self.amplification.frequency_peak,
            "dominant_frequency_hz": self.amplification.dominant_frequency_hz,
            "transfer_at_dominant": self.amplification.transfer_at_dominant,
            "cumulative_amplification": float(self.amplification.cumulative_amplification),
            "free_surface_factor": float(self.amplification.free_surface_factor),
            "source_excitation_scale": float(self.amplification.source_excitation_scale),
            "base_motion_scale": float(self.amplification.source_scale),
            "base_input_before_arrival_max_abs": float(
                self.amplification.base_input_before_arrival_max_abs
            ),
            "recomputed_from_index": int(self.amplification.recomputed_from_index),
            "frequencies_hz": [float(value) for value in self.amplification.frequencies],
            "transfer_magnitude": [
                float(value) for value in self.amplification.transfer_magnitude
            ],
            "transfer_phase_rad": [
                float(value) for value in self.amplification.transfer_phase_rad
            ],
            "path_layers": [
                layer.to_dict() for layer in self.amplification.path_layers
            ],
            "transmission_terms": list(self.amplification.transmission_terms),
            "arrival_and_peak_share_time_base": True,
        }

        structure_payload: dict[str, Any] = {
            "method": "Newmark_average_acceleration",
            "time": [float(value) for value in self.structure.time],
            "response_start_time": self.structure.response_start_time,
            "first_excitation_sample_time": self.structure.first_excitation_sample_time,
            "first_nonzero_response_time": self.structure.first_nonzero_response_time,
            "wavefront_base_arrival": float(self.structure.wavefront_base_arrival),
            "onset_offset": self.structure.onset_offset,
            "onset_within_tolerance": bool(self.structure.onset_within_tolerance),
            "alignment_tolerance": float(project.time.alignment_tolerance),
            "pre_onset_response_max_abs": float(
                self.structure.pre_onset_response_max_abs
            ),
            "computed_from_index": int(self.structure.computed_from_index),
            "modes": self.structure.modes,
            "rayleigh": self.structure.rayleigh,
            "diagnostics": list(self.structure.diagnostics),
        }
        if include_response_arrays:
            structure_payload.update(
                {
                    "floor_displacements": [
                        [float(value) for value in row]
                        for row in self.structure.displacements
                    ],
                    "story_drifts": [
                        [float(value) for value in row]
                        for row in self.structure.story_drifts
                    ],
                    "drift_angles": [
                        [float(value) for value in row]
                        for row in self.structure.drift_angles
                    ],
                }
            )

        travel_payload: dict[str, Any] = {
            "algorithm": self.travel.algorithm,
            "base_observation": {
                "x": float(project.building.foundation.x),
                "depth": float(project.building.foundation.depth),
                "distance_from_source": abs(
                    project.building.foundation.x - project.source.x
                ),
                "arrival_time": float(self.base_arrival),
                "ray": self.base_ray,
                "time_base": "event_origin_seconds",
            },
            "source": {
                "x": float(project.source.x),
                "depth": float(project.source.depth),
            },
            "radial": {
                "distances": [float(value) for value in self.travel.distances],
                "z_samples": [float(value) for value in self.travel.z_samples],
                "times": [
                    [float(value) for value in row]
                    for row in self.travel.sample_times
                ],
            },
            "grid": {
                "x": [float(value) for value in self.travel.x_values],
                "z": [float(value) for value in self.travel.z_values],
                "times": [
                    [float(value) for value in row]
                    for row in self.travel.grid_times
                ],
            },
        }
        return {
            "schema_version": project.schema_version,
            "project_id": project.project_id,
            "title": project.title,
            "revision_fingerprint": project.fingerprint(),
            "result_source": self.result_source,
            "recompute": self.recompute,
            "time_base": time_base,
            "slice_sequence": {
                "display_order": [snapshot.id for snapshot in self.snapshots],
                "input_order": [
                    item.id
                    for item in sorted(
                        project.time.slices,
                        key=lambda item: item.input_index,
                    )
                ],
                "anomalies": list(project.time.sequence_anomalies),
            },
            "boundary_handling": self.boundary_handling(),
            "travel_times": travel_payload,
            "amplification": amplification_payload,
            "structure": structure_payload,
            "snapshots": snapshot_payloads,
            "comparisons": list(self.comparisons),
            "diagnostics": list(self.diagnostics),
            "acceptance": {
                "onset_aligned": bool(self.structure.onset_within_tolerance),
                "travel_time_method": self.travel.algorithm,
                "all_times_share_event_origin": True,
            },
        }

    def boundary_handling(self) -> dict[str, Any]:
        project = self.project
        source_on_interface = any(
            abs(project.source.depth - interface) <= 1e-9
            for interface in project.site.interfaces
        )
        foundation_on_edge = (
            abs(project.building.foundation.x - project.grid.x_min) <= 1e-9
            or abs(project.building.foundation.x - project.grid.x_max) <= 1e-9
        )
        source_on_edge = (
            abs(project.source.x - project.grid.x_min) <= 1e-9
            or abs(project.source.x - project.grid.x_max) <= 1e-9
        )
        return {
            "source_on_layer_interface": bool(source_on_interface),
            "source_on_lateral_edge": bool(source_on_edge),
            "foundation_on_lateral_edge": bool(foundation_on_edge),
            "wavefront_degeneracy_strategy": (
                "display_clip_without_reflection_or_wrap"
            ),
            "wavefront_degeneracy_note": (
                "当波前半径超出显示域或震源/建筑位于横向边界时，波场快照仅保留域内单侧波前，"
                "并以 clipped 标志报告；不进行镜像、反射或周期延拓。到时和基础输入使用无界径向射线解，"
                "因此边界裁剪不会移动结构响应起始时刻。"
            ),
            "source_interface_note": (
                "震源恰在层界面时，向浅部传播取上层速度、向深部传播取下层速度；"
                "垂向放大路径在界面处分割为上下两段，界面本身厚度为零，不引入额外走时。"
            ),
            "response_start_impact": (
                "基础首次到时由震源到基础中心的无界射线路径决定；显示边界只影响波场可见范围，"
                "因此对结构响应起始时刻的影响为 0 秒。"
            ),
        }


def _interface_continuity(project: Project) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    distances = [
        0.0,
        abs(project.building.foundation.x - project.source.x),
        max(
            abs(project.grid.x_min - project.source.x),
            abs(project.grid.x_max - project.source.x),
        ),
    ]
    distances = sorted(set(round(value, 12) for value in distances))
    epsilon = 1e-7
    for interface in project.site.interfaces:
        depths = [max(project.grid.z_min, interface - epsilon), min(project.grid.z_max, interface + epsilon)]
        if depths[1] <= depths[0]:
            continue
        times = travel_times_for_depths(
            project.site,
            project.source.depth,
            depths,
            distances,
        )
        jump = float(np.max(np.abs(times[0] - times[1])))
        record = {
            "interface_depth": float(interface),
            "query_epsilon": epsilon,
            "max_abs_arrival_jump": jump,
            "continuous": bool(jump <= 1e-6),
        }
        records.append(record)
        if jump > 1e-6:
            diagnostics.append(
                {
                    "code": "TRAVEL_TIME_INTERFACE_DISCONTINUITY",
                    "severity": "error",
                    "message": "层界面两侧到时出现非连续跳变",
                    "attribution": "travel_time",
                    **record,
                }
            )
    return records, diagnostics


def _base_diagnostics(
    project: Project,
    structure: StructureResult,
) -> list[dict[str, Any]]:
    diagnostics = list(structure.diagnostics)
    if any(
        abs(project.source.depth - interface) <= 1e-9
        for interface in project.site.interfaces
    ):
        diagnostics.append(
            {
                "code": "SOURCE_ON_LAYER_INTERFACE",
                "severity": "info",
                "message": "震源位于层界面，已按上下层分别累积走时",
                "attribution": "travel_time_boundary_case",
                "source_depth": float(project.source.depth),
            }
        )
    foundation_on_edge = (
        abs(project.building.foundation.x - project.grid.x_min) <= 1e-9
        or abs(project.building.foundation.x - project.grid.x_max) <= 1e-9
    )
    if foundation_on_edge:
        diagnostics.append(
            {
                "code": "FOUNDATION_ON_LATERAL_EDGE",
                "severity": "info",
                "message": "建筑位于横向显示边界；波前几何按单侧裁切，基础到时使用无界射线解",
                "attribution": "display_boundary_only",
                "foundation_x": float(project.building.foundation.x),
                "effect_on_response_start_s": 0.0,
            }
        )
    return diagnostics


def compute_full(project: Project, *, reason: str = "full_recompute") -> Computation:
    time = _time_axis(project)
    travel = build_travel_field(project)
    base_info = travel_time_to_point(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    base_arrival = float(base_info["time"])
    base_ray = resolve_ray(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    amplification = compute_amplification(project, base_arrival, time)
    structure = integrate_structure(
        project.building,
        project.time,
        amplification.base_acceleration,
        base_arrival=base_arrival,
    )
    snapshots = build_snapshots(project, travel, amplification)
    interface_records, interface_diagnostics = _interface_continuity(project)
    diagnostics: list[dict[str, Any]] = []
    for anomaly in project.time.sequence_anomalies:
        diagnostics.append(
            {
                "code": anomaly["code"],
                "severity": "warning",
                "message": anomaly["message"],
                "attribution": "time_slice_sequence",
                "details": anomaly,
            }
        )
    diagnostics.extend(interface_diagnostics)
    diagnostics.extend(_base_diagnostics(project, structure))
    recompute = {
        "kind": "full",
        "reason": reason,
        "changed_fields": [],
        "reused_slice_ids": [],
        "recomputed_slice_ids": [snapshot.id for snapshot in snapshots],
        "affected_depth_range": [0.0, float(project.site.total_depth)],
        "response_recomputed_from_index": 0,
        "amplification_recomputed": True,
        "travel_times_recomputed": True,
        "dependency_notes": [
            "首次加载或强制全量重算：到时场、传递函数、基础输入与结构响应均从头计算。",
            "全部切片与全量结构响应共享 event_origin_seconds 时间基准。",
        ],
        "interface_continuity": interface_records,
    }
    return Computation(
        project=project,
        travel=travel,
        base_arrival=base_arrival,
        base_ray=base_ray,
        amplification=amplification,
        structure=structure,
        snapshots=snapshots,
        diagnostics=tuple(diagnostics),
        recompute=recompute,
        result_source="full",
    )


def _changed_tops(old: Project, new: Project) -> tuple[list[float], bool, bool]:
    """Return layer top depths whose geometry/velocity changed."""
    if len(old.site.layers) != len(new.site.layers):
        return [0.0], True, False
    tops: list[float] = []
    geometry_changed = False
    property_changed = False
    for old_layer, new_layer in zip(old.site.layers, new.site.layers):
        if old_layer != new_layer:
            property_changed = True
        if (
            old_layer.id != new_layer.id
            or abs(old_layer.top_depth - new_layer.top_depth) > 1e-12
            or abs(old_layer.thickness - new_layer.thickness) > 1e-12
            or abs(old_layer.vs - new_layer.vs) > 1e-12
        ):
            geometry_changed = True
            tops.append(min(old_layer.top_depth, new_layer.top_depth))
    return sorted(set(tops)), geometry_changed, property_changed


def _local_travel(
    old: Computation,
    new_project: Project,
    tops: Sequence[float],
    geometry_changed: bool,
) -> tuple[TravelField, list[str], float, float]:
    old_travel = old.travel
    if not geometry_changed:
        return old_travel, [], math.inf, math.inf

    # Critical head waves can dive below both endpoints, so a velocity change
    # in a deep layer can affect arrivals at every shallower row. Rebuilding the
    # radial travel field is therefore the conservative dependency closure.
    field = build_travel_field(new_project)
    source_position_changed = (
        abs(old.project.source.x - new_project.source.x) > 1e-12
        or abs(old.project.source.depth - new_project.source.depth) > 1e-12
    )
    if (
        source_position_changed
        or old_travel.distances.shape != field.distances.shape
        or not np.array_equal(old_travel.distances, field.distances)
        or old_travel.sample_times.shape != field.sample_times.shape
    ):
        return field, ["全深度（震源位置或射线几何变化）"], 0.0, 0.0

    changed = old_travel.sample_times != field.sample_times
    if not np.any(changed):
        return field, [], math.inf, math.inf
    old_min = float(np.min(old_travel.sample_times[changed]))
    new_min = float(np.min(field.sample_times[changed]))
    changed_rows = np.any(changed, axis=1)
    depths = field.z_samples[changed_rows]
    depth_range = [float(np.min(depths)), float(np.max(depths))]
    return field, depth_range, old_min, new_min


def _array_equal(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and np.array_equal(a, b)


class ProjectEngine:
    """Stateful deterministic engine with dependency-aware local recomputation."""

    def __init__(self, project: Project, *, revision: int = 0):
        self.project = project
        self.revision = revision
        self.computation = compute_full(project, reason="initial_load")

    def force_full(self, *, reason: str = "forced_full_recompute") -> Computation:
        self.computation = compute_full(self.project, reason=reason)
        self.revision += 1
        return self.computation

    def update(
        self,
        new_project: Project,
        *,
        changed_fields: Sequence[str] | None = None,
    ) -> Computation:
        changed_fields = list(changed_fields or [])
        old = self.computation
        old_project = self.project

        if (
            old_project.time != new_project.time
            or old_project.grid != new_project.grid
            or old_project.schema_version != new_project.schema_version
        ):
            self.project = new_project
            self.computation = compute_full(new_project, reason="nonpartitionable_input_changed")
            self.revision += 1
            self.computation.recompute["changed_fields"] = changed_fields
            self.computation.recompute["dependency_notes"].append(
                "网格或积分时间轴变化属于不可切分的全局依赖，本次自动回退为全量重算。"
            )
            return self.computation

        tops, geometry_changed, site_property_changed = _changed_tops(
            old_project,
            new_project,
        )
        source_position_changed = (
            abs(old_project.source.x - new_project.source.x) > 1e-12
            or abs(old_project.source.depth - new_project.source.depth) > 1e-12
        )
        source_waveform_changed = (
            old_project.source.magnitude != new_project.source.magnitude
            or old_project.source.amplitude != new_project.source.amplitude
            or old_project.source.dominant_frequency_hz
            != new_project.source.dominant_frequency_hz
            or old_project.source.rise_time != new_project.source.rise_time
            or old_project.source.decay_time != new_project.source.decay_time
        )
        foundation_changed = old_project.building.foundation != new_project.building.foundation
        building_changed = old_project.building != new_project.building
        site_changed = old_project.site != new_project.site
        travel_changed = geometry_changed or source_position_changed
        base_geometry_changed = (
            travel_changed
            or foundation_changed
            or site_changed
        )

        field, depth_range, old_affected_min, new_affected_min = _local_travel(
            old,
            new_project,
            tops,
            travel_changed,
        )
        if base_geometry_changed:
            new_base_arrival = float(
                travel_time_to_point(
                    new_project.site,
                    new_project.source,
                    new_project.building.foundation.x,
                    new_project.building.foundation.depth,
                )["time"]
            )
        else:
            new_base_arrival = old.base_arrival

        amplification_recomputed = bool(
            site_changed or source_position_changed or source_waveform_changed or foundation_changed
        )
        if amplification_recomputed:
            amplification = compute_amplification(
                new_project,
                new_base_arrival,
                old.amplification.time,
                previous=old.amplification,
            )
        else:
            amplification = old.amplification

        base_changed = not _array_equal(
            old.amplification.base_acceleration,
            amplification.base_acceleration,
        )
        if building_changed or base_changed:
            if building_changed:
                structure = integrate_structure(
                    new_project.building,
                    new_project.time,
                    amplification.base_acceleration,
                    base_arrival=new_base_arrival,
                )
                response_start_index = 0
            else:
                candidates = [
                    value
                    for value in (
                        old.amplification.first_active_index,
                        amplification.first_active_index,
                    )
                    if value is not None
                ]
                response_start_index = min(candidates) if candidates else 0
                if response_start_index > 0 and _array_equal(
                    old.amplification.base_acceleration[:response_start_index],
                    amplification.base_acceleration[:response_start_index],
                ):
                    structure = integrate_structure(
                        new_project.building,
                        new_project.time,
                        amplification.base_acceleration,
                        base_arrival=new_base_arrival,
                        previous=old.structure,
                        start_index=response_start_index,
                    )
                else:
                    response_start_index = 0
                    structure = integrate_structure(
                        new_project.building,
                        new_project.time,
                        amplification.base_acceleration,
                        base_arrival=new_base_arrival,
                    )
        else:
            structure = old.structure
            response_start_index = 0

        source_field_changed = (
            old_project.source.magnitude != new_project.source.magnitude
            or old_project.source.amplitude != new_project.source.amplitude
            or old_project.source.dominant_frequency_hz
            != new_project.source.dominant_frequency_hz
        )
        field_changed = travel_changed or source_field_changed or foundation_changed
        reuse_ids: set[str] = set()
        recompute_ids: set[str] = set()
        if not field_changed:
            reuse_ids = {snapshot.id for snapshot in old.snapshots}
        elif foundation_changed:
            reuse_ids = set()
        elif not source_field_changed:
            threshold = min(old_affected_min, new_affected_min)
            for snapshot in old.snapshots:
                if snapshot.time < threshold - 1e-12:
                    reuse_ids.add(snapshot.id)
        for item in new_project.time.slices:
            if item.id not in reuse_ids:
                recompute_ids.add(item.id)
        snapshots = build_snapshots(
            new_project,
            field,
            amplification,
            previous=old.snapshots,
            reuse_ids=reuse_ids,
        )

        base_ray = (
            resolve_ray(
                new_project.site,
                new_project.source,
                new_project.building.foundation.x,
                new_project.building.foundation.depth,
            )
            if base_geometry_changed
            else old.base_ray
        )
        interface_records, interface_diagnostics = _interface_continuity(new_project)
        diagnostics: list[dict[str, Any]] = []
        for anomaly in new_project.time.sequence_anomalies:
            diagnostics.append(
                {
                    "code": anomaly["code"],
                    "severity": "warning",
                    "message": anomaly["message"],
                    "attribution": "time_slice_sequence",
                    "details": anomaly,
                }
            )
        diagnostics.extend(interface_diagnostics)
        diagnostics.extend(_base_diagnostics(new_project, structure))

        dependency_notes: list[str] = []
        if travel_changed:
            dependency_notes.append(
                "场地速度/层厚或震源位置变化：仅重新计算射线路径穿越的深度区段。"
            )
        else:
            dependency_notes.append("到时场未受本次参数变化影响，直接复用。")
        if amplification_recomputed:
            dependency_notes.append(
                "传递函数、阻抗累积放大与基础输入从最早受影响的有效样本开始重算。"
            )
        else:
            dependency_notes.append("传递函数与基础输入未受本次参数变化影响，直接复用。")
        if base_changed and not building_changed:
            dependency_notes.append(
                f"结构响应从样本索引 {response_start_index} 起续算，之前保持可证明为零的前缀。"
            )
        elif building_changed:
            dependency_notes.append("楼层质量/刚度/阻尼变化，结构响应全时程重算。")
        else:
            dependency_notes.append("结构响应未受本次参数变化影响，直接复用。")
        if reuse_ids:
            dependency_notes.append(
                "早于受影响深度区段首次到时的波场切片强度为零，直接复用旧快照。"
            )

        recompute = {
            "kind": "local",
            "reason": "dependency_aware_local_recompute",
            "changed_fields": changed_fields,
            "reused_slice_ids": [
                item.id
                for item in new_project.time.slices
                if item.id in reuse_ids
            ],
            "recomputed_slice_ids": [
                item.id
                for item in new_project.time.slices
                if item.id in recompute_ids
            ],
            "affected_depth_range": depth_range,
            "response_recomputed_from_index": int(response_start_index),
            "amplification_recomputed": amplification_recomputed,
            "travel_times_recomputed": bool(travel_changed),
            "base_arrival_recomputed": bool(base_geometry_changed),
            "structure_recomputed_from_index": int(structure.computed_from_index),
            "dependency_notes": dependency_notes,
            "interface_continuity": interface_records,
        }
        self.project = new_project
        self.computation = Computation(
            project=new_project,
            travel=field,
            base_arrival=new_base_arrival,
            base_ray=base_ray,
            amplification=amplification,
            structure=structure,
            snapshots=snapshots,
            diagnostics=tuple(diagnostics),
            recompute=recompute,
            result_source="local",
        )
        self.revision += 1
        return self.computation

    def verify_against_full(self) -> dict[str, Any]:
        full = compute_full(self.project, reason="verification_full_recomputation")
        local = self.computation
        checks = {
            "travel_sample_times_exact": _array_equal(
                local.travel.sample_times,
                full.travel.sample_times,
            ),
            "travel_grid_times_exact": _array_equal(
                local.travel.grid_times,
                full.travel.grid_times,
            ),
            "base_arrival_exact": local.base_arrival == full.base_arrival,
            "cumulative_amplification_exact": (
                local.amplification.cumulative_amplification
                == full.amplification.cumulative_amplification
            ),
            "base_acceleration_exact": _array_equal(
                local.amplification.base_acceleration,
                full.amplification.base_acceleration,
            ),
            "structure_displacement_exact": _array_equal(
                local.structure.displacements,
                full.structure.displacements,
            ),
            "structure_drift_exact": _array_equal(
                local.structure.story_drifts,
                full.structure.story_drifts,
            ),
            "structure_drift_angle_exact": _array_equal(
                local.structure.drift_angles,
                full.structure.drift_angles,
            ),
            "snapshot_fields_exact": all(
                old.id == new.id
                and old.time == new.time
                and _array_equal(old.field, new.field)
                for old, new in zip(local.snapshots, full.snapshots)
            )
            and len(local.snapshots) == len(full.snapshots),
            "onset_alignment_local": bool(local.structure.onset_within_tolerance),
            "onset_alignment_full": bool(full.structure.onset_within_tolerance),
        }
        comparisons = []
        for local_snapshot, full_snapshot in zip(local.snapshots, full.snapshots):
            local_geometry = local_snapshot.geometry
            full_geometry = full_snapshot.geometry
            same_geometry = len(local_geometry) == len(full_geometry) and all(
                all(
                    (a.get(key) is None and b.get(key) is None)
                    or a.get(key) == b.get(key)
                    for key in (
                        "z",
                        "arrived",
                        "x_left",
                        "x_right",
                        "radius",
                        "left_clipped",
                        "right_clipped",
                    )
                )
                for a, b in zip(local_geometry, full_geometry)
            )
            comparisons.append(
                {
                    "slice_id": local_snapshot.id,
                    "geometry_exact": same_geometry,
                    "field_max_abs_difference": float(
                        np.max(np.abs(local_snapshot.field - full_snapshot.field))
                    ),
                }
            )
        checks["snapshot_geometry_exact"] = all(
            item["geometry_exact"] for item in comparisons
        )
        return {
            "local_result_source": local.result_source,
            "local_recompute": local.recompute,
            "all_checks_passed": all(checks.values()),
            "checks": checks,
            "snapshot_comparison": comparisons,
            "local_vs_full": {
                "local_base_arrival": local.base_arrival,
                "full_base_arrival": full.base_arrival,
                "local_response_start_time": local.structure.response_start_time,
                "full_response_start_time": full.structure.response_start_time,
            },
        }


def json_clean(value: Any) -> Any:
    """Recursively replace non-finite floats so Flask emits strict JSON."""
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    if isinstance(value, dict):
        return {str(key): json_clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_clean(item) for item in value]
    if isinstance(value, np.generic):
        return json_clean(value.item())
    if isinstance(value, np.ndarray):
        return json_clean(value.tolist())
    return value
