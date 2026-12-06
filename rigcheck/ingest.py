"""Parsing and strict validation of the delivered local files.

Nothing here is silently corrected: malformed structure, broken marker/skeleton
correspondence, weight sums != 1 or incomplete bindings raise typed errors with
stable codes from :mod:`rigcheck.errors`.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    CorrespondenceError,
    InputFormatError,
    MarkerFrameError,
    MarkerMapError,
    MarkerJointMissingError,
    MeshStructureError,
    TruthDataError,
    WeightBoneUnknownError,
    WeightStructureError,
    WeightSumError,
)
from .naming import (
    CANONICAL_JOINTS,
    UnitRecord,
    build_unit_record,
    canonical_joint_name,
    normalize_angles,
    normalize_positions,
)
from .topology import MeshTopology, build_topology

WEIGHT_SUM_TOL = 1e-6


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError as exc:
        raise InputFormatError(f"Required file not found: {path}",
                               details={"path": str(path)}) from exc
    except json.JSONDecodeError as exc:
        raise InputFormatError(f"Invalid JSON in {path}: {exc}",
                               details={"path": str(path), "line": exc.lineno}) from exc
    if not isinstance(payload, dict):
        raise InputFormatError(f"Expected a JSON object in {path}.",
                               details={"path": str(path)})
    return payload


def read_csv_rows(path: Path, required_columns: list[str]) -> tuple[list[str], list[dict[str, str]]]:
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = reader.fieldnames or []
            missing = [column for column in required_columns if column not in columns]
            if missing:
                raise InputFormatError(
                    f"CSV {path.name} is missing columns {missing}; found {columns}.",
                    details={"path": str(path), "missing": missing, "columns": columns},
                )
            rows = list(reader)
    except FileNotFoundError as exc:
        raise InputFormatError(f"Required CSV not found: {path}",
                               details={"path": str(path)}) from exc
    except csv.Error as exc:
        raise InputFormatError(f"Malformed CSV {path}: {exc}",
                               details={"path": str(path)}) from exc
    return columns, rows


def _float(value: str, *, path: Path, column: str, row_index: int) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise InputFormatError(
            f"Non-numeric value {value!r} in {path.name} column {column} row {row_index}.",
            details={"path": str(path), "column": column, "row": row_index, "value": value},
        ) from exc


@dataclass
class SkeletonData:
    order: list[str]
    rest_offsets: np.ndarray       # (J, 3) canonical/dense order, metres
    parent_indices: np.ndarray     # (J,) -1 root
    limits: np.ndarray             # (J, 3, 2) rad
    aliases: dict[str, list[str]]
    raw_joints: list[dict[str, Any]]
    unit_record: UnitRecord

    def joint_index(self, name: str) -> int:
        canonical = canonical_joint_name(name, known=set(self.order))
        return self.order.index(canonical)


@dataclass
class MarkerMapData:
    markers: list[dict[str, Any]]
    marker_ids: list[str]
    joint_index: np.ndarray        # (M,) dense skeleton index
    roles: list[str]
    offsets: np.ndarray            # (M, 3) metres

    def index_of(self, marker_id: str) -> int:
        return self.marker_ids.index(marker_id)


@dataclass
class MarkerTrack:
    segment_id: str
    frame_count: int
    fps: float
    times_s: np.ndarray
    positions: np.ndarray          # (F, M, 3) metres (zeros where masked)
    observed: np.ndarray           # (F, M) bool
    marker_ids: list[str]


@dataclass
class MeshData:
    vertices: np.ndarray           # (N, 3) metres
    faces: np.ndarray              # (F, 3)
    topology: MeshTopology
    weights: np.ndarray            # (N, J) dense, rows sum to 1
    max_bones_per_vertex: int


@dataclass
class Dataset:
    root: Path
    scene: dict[str, Any]
    config: dict[str, Any]
    units: UnitRecord
    skeleton: SkeletonData
    marker_map: MarkerMapData
    mesh: MeshData
    camera: dict[str, Any]
    segments: list[dict[str, Any]]
    expected_defects: dict[str, Any]
    generation_manifest: dict[str, Any] | None

    def segment(self, segment_id: str) -> dict[str, Any]:
        for segment in self.segments:
            if segment["segment_id"] == segment_id:
                return segment
        from .errors import SegmentNotFoundError

        raise SegmentNotFoundError(
            f"Segment {segment_id!r} not found; available: {[s['segment_id'] for s in self.segments]}.",
            details={"segment_id": segment_id},
        )

    def path(self, relative: str) -> Path:
        return self.root / relative


def load_skeleton(root: Path, units: UnitRecord) -> SkeletonData:
    payload = load_json(root / "skeleton.json")
    raw_joints = payload.get("joints")
    if not isinstance(raw_joints, list) or not raw_joints:
        raise InputFormatError("skeleton.json must contain a non-empty 'joints' list.")

    by_id: dict[str, dict[str, Any]] = {}
    for position, joint in enumerate(raw_joints):
        if not isinstance(joint, dict) or "id" not in joint:
            raise InputFormatError(f"Skeleton joint at index {position} lacks an 'id'.")
        canonical = canonical_joint_name(joint["id"])
        if canonical in by_id:
            raise MarkerMapError(  # structural duplicate in skeleton
                f"Duplicate skeleton joint {canonical!r} in skeleton.json.",
                details={"joint": canonical},
            )
        by_id[canonical] = joint

    missing_canonical = [joint_id for joint_id in CANONICAL_JOINTS if joint_id not in by_id]
    if missing_canonical:
        raise MeshStructureError(
            "Skeleton is missing required canonical joints: " + ", ".join(missing_canonical),
            details={"missing": missing_canonical},
        )

    order = list(CANONICAL_JOINTS)
    rest_offsets = np.zeros((len(order), 3), dtype=np.float64)
    parent_indices = np.full(len(order), -1, dtype=np.int64)
    limits = np.zeros((len(order), 3, 2), dtype=np.float64)
    aliases: dict[str, list[str]] = {}

    for dense_index, joint_id in enumerate(order):
        joint = by_id[joint_id]
        offset = joint.get("rest_offset_m")
        if not isinstance(offset, list) or len(offset) != 3:
            raise MeshStructureError(
                f"Joint {joint_id} has invalid rest_offset_m {offset!r}; need 3 numbers.",
                details={"joint": joint_id},
            )
        rest_offsets[dense_index] = normalize_positions(np.asarray(offset, dtype=float), units)

        parent = joint.get("parent")
        if parent is not None:
            parent_canonical = canonical_joint_name(parent, known=set(order))
            parent_indices[dense_index] = order.index(parent_canonical)

        joint_limits = joint.get("limits_rad", {})
        for axis_index, axis in enumerate(("x", "y", "z")):
            range_values = joint_limits.get(axis)
            if not isinstance(range_values, list) or len(range_values) != 2:
                raise MeshStructureError(
                    f"Joint {joint_id} limits_rad.{axis} must be [min, max].",
                    details={"joint": joint_id, "axis": axis},
                )
            low = normalize_angles(np.asarray([range_values[0]], dtype=float), units)[0]
            high = normalize_angles(np.asarray([range_values[1]], dtype=float), units)[0]
            if not (np.isfinite(low) and np.isfinite(high)) or low >= high:
                from .errors import LimitsError

                raise LimitsError(
                    f"Joint {joint_id} axis {axis} has inverted/non-finite limits [{low}, {high}].",
                    details={"joint": joint_id, "axis": axis, "low": low, "high": high},
                )
            limits[dense_index, axis_index, :] = [low, high]

        declared_aliases = joint.get("aliases", []) or []
        if not isinstance(declared_aliases, list):
            raise InputFormatError(f"Joint {joint_id} aliases must be a list.")
        aliases[joint_id] = [str(alias) for alias in declared_aliases]

    # Hierarchy sanity: every parent chain must terminate at the root and no
    # cycles are allowed.  Canonical order is parent-before-child in our rig.
    for dense_index in range(len(order)):
        seen: set[int] = set()
        cursor = dense_index
        while cursor >= 0:
            if cursor in seen:
                raise MeshStructureError(
                    f"Skeleton hierarchy contains a cycle through joint {order[dense_index]}.",
                    details={"joint": order[dense_index]},
                )
            seen.add(cursor)
            cursor = int(parent_indices[cursor])
    root_count = int(np.sum(parent_indices < 0))
    if root_count != 1:
        raise MeshStructureError(f"Skeleton must have exactly one root joint, found {root_count}.")

    return SkeletonData(order=order, rest_offsets=rest_offsets,
                        parent_indices=parent_indices, limits=limits,
                        aliases=aliases, raw_joints=raw_joints, unit_record=units)


def load_marker_map(root: Path, skeleton: SkeletonData) -> MarkerMapData:
    payload = load_json(root / "markers" / "marker_map.json")
    markers = payload.get("markers")
    if not isinstance(markers, list) or not markers:
        raise MarkerMapError("marker_map.json must contain a non-empty 'markers' list.")

    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_index: set[int] = set()
    for position, marker in enumerate(markers):
        if not isinstance(marker, dict):
            raise MarkerMapError(f"Marker entry {position} is not an object.")
        marker_id = marker.get("marker_id")
        marker_index = marker.get("marker_index", position)
        if not isinstance(marker_id, str) or not marker_id:
            raise MarkerMapError(f"Marker at position {position} has no marker_id.")
        if marker_id in seen_ids:
            raise MarkerMapError(f"Duplicate marker_id {marker_id!r} in marker map.",
                                 details={"marker_id": marker_id})
        if not isinstance(marker_index, int) or marker_index in seen_index:
            raise MarkerMapError(f"Marker {marker_id!r} has invalid/duplicate marker_index {marker_index!r}.")
        seen_ids.add(marker_id)
        seen_index.add(marker_index)

        joint_raw = marker.get("joint")
        if joint_raw is None:
            raise MarkerJointMissingError(
                f"Marker {marker_id!r} has no 'joint' correspondence.",
                details={"marker_id": marker_id},
            )
        try:
            joint_canonical = canonical_joint_name(joint_raw, known=set(skeleton.order))
        except Exception as exc:  # JointNameError already carries the code
            if isinstance(exc, (MarkerJointMissingError,)):
                raise
            raise MarkerJointMissingError(
                f"Marker {marker_id!r} maps to unknown skeleton joint {joint_raw!r}.",
                details={"marker_id": marker_id, "joint": joint_raw},
            ) from exc

        role = marker.get("role")
        if role not in {"origin", "axis_x", "axis_y"}:
            raise MarkerMapError(
                f"Marker {marker_id!r} has invalid role {role!r}; expected origin/axis_x/axis_y.",
                details={"marker_id": marker_id, "role": role},
            )
        offset = marker.get("local_offset_m")
        if not isinstance(offset, list) or len(offset) != 3:
            raise MarkerMapError(f"Marker {marker_id!r} local_offset_m must be 3 numbers.")
        offset_array = normalize_positions(np.asarray(offset, dtype=float), skeleton.unit_record)
        if role == "origin" and np.linalg.norm(offset_array) > 1e-9:
            raise MarkerMapError(f"Origin marker {marker_id!r} must have zero local offset.")
        if role in {"axis_x", "axis_y"} and np.linalg.norm(offset_array) < 1e-9:
            raise MarkerMapError(f"Axis marker {marker_id!r} must have a non-zero offset.")

        parsed.append({
            "marker_index": int(marker_index),
            "marker_id": marker_id,
            "joint": joint_canonical,
            "joint_index": skeleton.order.index(joint_canonical),
            "role": role,
            "local_offset_m": offset_array,
        })

    parsed.sort(key=lambda item: item["marker_index"])
    expected_indices = list(range(len(parsed)))
    if [item["marker_index"] for item in parsed] != expected_indices:
        raise MarkerMapError("marker_index values must be contiguous 0..M-1 after sorting.")

    # Bidirectional completeness: every tracked joint needs exactly one full
    # cluster; every mapped joint must be tracked (all skeleton joints tracked
    # in this delivery).
    cluster: dict[str, dict[str, int]] = {
        joint_id: {"origin": 0, "axis_x": 0, "axis_y": 0} for joint_id in skeleton.order
    }
    for marker in parsed:
        cluster[marker["joint"]][marker["role"]] += 1
    incomplete: list[dict[str, Any]] = []
    for joint_id, roles in cluster.items():
        missing_roles = [role for role, count in roles.items() if count != 1]
        if missing_roles:
            incomplete.append({"joint": joint_id, "missing_or_duplicate_roles": missing_roles,
                               "counts": roles})
    if incomplete:
        raise CorrespondenceError(
            "Marker/skeleton correspondence is incomplete: each tracked joint needs exactly "
            "one origin, one axis_x and one axis_y marker.",
            details={"incomplete_joints": incomplete},
        )

    return MarkerMapData(
        markers=parsed,
        marker_ids=[item["marker_id"] for item in parsed],
        joint_index=np.asarray([item["joint_index"] for item in parsed], dtype=np.int64),
        roles=[item["role"] for item in parsed],
        offsets=np.stack([item["local_offset_m"] for item in parsed]),
    )


def load_marker_track(path: Path, marker_map: MarkerMapData, unit_record: UnitRecord,
                      segment_id: str) -> MarkerTrack:
    _, rows = read_csv_rows(path, ["frame", "time_s", "marker_id", "x_m", "y_m", "z_m", "observed"])
    marker_position: dict[tuple[int, str], np.ndarray] = {}
    observed_map: dict[tuple[int, str], bool] = {}
    frames_seen: set[int] = set()
    for row_index, row in enumerate(rows):
        frame = int(_float(row["frame"], path=path, column="frame", row_index=row_index))
        marker_id = row["marker_id"].strip()
        if marker_id not in marker_map.marker_ids:
            raise MarkerFrameError(
                f"Trajectory {path.name} references unknown marker {marker_id!r}.",
                details={"segment": segment_id, "frame": frame, "marker_id": marker_id},
            )
        observed_raw = row["observed"].strip()
        if observed_raw not in {"0", "1"}:
            raise MarkerFrameError(
                f"Invalid observed flag {observed_raw!r} for {marker_id} frame {frame}.",
                details={"segment": segment_id, "frame": frame, "marker_id": marker_id},
            )
        key = (frame, marker_id)
        if key in marker_position:
            raise MarkerFrameError(
                f"Duplicate trajectory row for marker {marker_id} at frame {frame}.",
                details={"segment": segment_id, "frame": frame, "marker_id": marker_id},
            )
        position = np.array([
            _float(row["x_m"], path=path, column="x_m", row_index=row_index),
            _float(row["y_m"], path=path, column="y_m", row_index=row_index),
            _float(row["z_m"], path=path, column="z_m", row_index=row_index),
        ], dtype=np.float64)
        marker_position[key] = position
        observed_map[key] = observed_raw == "1"
        frames_seen.add(frame)

    if not frames_seen:
        raise MarkerFrameError(f"Marker trajectory {path} has no frames.",
                               details={"segment": segment_id})
    frame_count = max(frames_seen) + 1
    expected_frames = set(range(frame_count))
    if frames_seen != expected_frames:
        missing_frames = sorted(expected_frames - frames_seen)
        raise MarkerFrameError(
            f"Marker trajectory {path} has non-contiguous frames; missing {missing_frames[:10]}...",
            details={"segment": segment_id, "missing_frames": missing_frames[:50]},
        )

    marker_count = len(marker_map.marker_ids)
    positions = np.zeros((frame_count, marker_count, 3), dtype=np.float64)
    observed = np.zeros((frame_count, marker_count), dtype=bool)
    for frame in range(frame_count):
        for marker_index, marker_id in enumerate(marker_map.marker_ids):
            key = (frame, marker_id)
            if key not in marker_position:
                raise MarkerFrameError(
                    f"Trajectory {path.name} is missing row for marker {marker_id} at frame {frame}.",
                    details={"segment": segment_id, "frame": frame, "marker_id": marker_id},
                )
            positions[frame, marker_index] = marker_position[key]
            observed[frame, marker_index] = observed_map[key]

    positions = normalize_positions(positions, unit_record)
    times = np.arange(frame_count, dtype=np.float64) / unit_record.fps
    return MarkerTrack(segment_id=segment_id, frame_count=frame_count,
                        fps=unit_record.fps,
                        times_s=times, positions=positions, observed=observed,
                        marker_ids=list(marker_map.marker_ids))


def load_mesh(root: Path, skeleton: SkeletonData) -> MeshData:
    _, vertex_rows = read_csv_rows(root / "mesh" / "mesh_vertices.csv",
                                   ["vertex_id", "x_m", "y_m", "z_m"])
    vertices_by_id: dict[int, np.ndarray] = {}
    for row_index, row in enumerate(vertex_rows):
        vertex_id = int(_float(row["vertex_id"], path=root / "mesh" / "mesh_vertices.csv",
                               column="vertex_id", row_index=row_index))
        if vertex_id in vertices_by_id:
            raise MeshStructureError(f"Duplicate vertex_id {vertex_id} in mesh_vertices.csv.")
        point = np.array([
            _float(row["x_m"], path=root / "mesh" / "mesh_vertices.csv", column="x_m", row_index=row_index),
            _float(row["y_m"], path=root / "mesh" / "mesh_vertices.csv", column="y_m", row_index=row_index),
            _float(row["z_m"], path=root / "mesh" / "mesh_vertices.csv", column="z_m", row_index=row_index),
        ])
        vertices_by_id[vertex_id] = point
    vertex_count = len(vertices_by_id)
    if set(vertices_by_id) != set(range(vertex_count)):
        raise MeshStructureError("mesh_vertices.csv vertex_id values must be contiguous 0..N-1.")
    vertices = np.stack([vertices_by_id[v] for v in range(vertex_count)])

    _, face_rows = read_csv_rows(root / "mesh" / "faces.csv", ["face_id", "a", "b", "c"])
    faces = np.zeros((len(face_rows), 3), dtype=np.int64)
    for row_index, row in enumerate(face_rows):
        face_id = int(_float(row["face_id"], path=root / "mesh" / "faces.csv",
                             column="face_id", row_index=row_index))
        if face_id != row_index:
            raise MeshStructureError(
                f"faces.csv face_id {face_id} at row {row_index} is not contiguous/ordered.")
        faces[row_index] = [int(_float(row[column], path=root / "mesh" / "faces.csv",
                                      column=column, row_index=row_index))
                            for column in ("a", "b", "c")]

    topology = build_topology(vertices, faces)

    edges_path = root / "mesh" / "edges.csv"
    if edges_path.exists():
        _, edge_rows = read_csv_rows(edges_path, ["edge_id", "a", "b", "rest_length_m"])
        if len(edge_rows) != topology.edges.shape[0]:
            raise MeshStructureError(
                f"edges.csv has {len(edge_rows)} rows but topology derives {topology.edges.shape[0]} edges.")
        for row_index, row in enumerate(edge_rows):
            edge_id = int(_float(row["edge_id"], path=edges_path, column="edge_id", row_index=row_index))
            if edge_id != row_index:
                raise MeshStructureError(f"edges.csv edge_id {edge_id} not ordered at row {row_index}.")
            a = int(_float(row["a"], path=edges_path, column="a", row_index=row_index))
            b = int(_float(row["b"], path=edges_path, column="b", row_index=row_index))
            expected_pair = tuple(topology.edges[edge_id])
            if tuple(sorted((a, b))) != expected_pair:
                raise MeshStructureError(
                    f"edges.csv edge {edge_id} is ({a},{b}); topology expects {expected_pair}.")

    weights = np.zeros((vertex_count, len(skeleton.order)), dtype=np.float64)
    weight_counts = np.zeros(vertex_count, dtype=np.int64)
    seen_pairs: set[tuple[int, int]] = set()
    weight_path = root / "mesh" / "weights.csv"
    _, weight_rows = read_csv_rows(weight_path, ["vertex_id", "bone_id", "weight"])
    for row_index, row in enumerate(weight_rows):
        vertex_id = int(_float(row["vertex_id"], path=weight_path, column="vertex_id", row_index=row_index))
        if not 0 <= vertex_id < vertex_count:
            raise WeightStructureError(
                f"weights.csv references unknown vertex_id {vertex_id}.",
                details={"row": row_index, "vertex_id": vertex_id})
        bone_raw = row["bone_id"].strip()
        try:
            bone_index = skeleton.joint_index(bone_raw)
        except Exception as exc:
            raise WeightBoneUnknownError(
                f"Weight row for vertex {vertex_id} references unknown bone {bone_raw!r}.",
                details={"vertex_id": vertex_id, "bone_id": bone_raw},
            ) from exc
        weight_value = _float(row["weight"], path=weight_path, column="weight", row_index=row_index)
        if weight_value < 0.0:
            raise WeightStructureError(f"Negative weight {weight_value} for vertex {vertex_id}, bone {bone_raw}.")
        pair = (vertex_id, bone_index)
        if pair in seen_pairs:
            raise WeightStructureError(
                f"Duplicate weight binding for vertex {vertex_id} bone {bone_raw}.")
        seen_pairs.add(pair)
        weights[vertex_id, bone_index] += weight_value
        weight_counts[vertex_id] += 1

    missing_vertices = np.nonzero(weight_counts == 0)[0].tolist()
    if missing_vertices:
        raise WeightStructureError(
            f"{len(missing_vertices)} mesh vertices have no weights: first ids {missing_vertices[:10]}.",
            details={"vertex_ids": missing_vertices[:50]})
    over_four = np.nonzero(weight_counts > 4)[0].tolist()
    if over_four:
        raise WeightStructureError(
            f"Vertices bind more than 4 bones: first ids {over_four[:10]} "
            f"(counts {weight_counts[over_four[:10]].tolist()}).",
            details={"vertex_ids": over_four[:50], "max_count": int(weight_counts.max())})
    row_sums = weights.sum(axis=1)
    bad_sum = np.nonzero(np.abs(row_sums - 1.0) > WEIGHT_SUM_TOL)[0].tolist()
    if bad_sum:
        first = bad_sum[0]
        raise WeightSumError(
            f"Weight sums must equal 1 (tol {WEIGHT_SUM_TOL}); vertex {first} sums to "
            f"{row_sums[first]:.12f}; {len(bad_sum)} vertices violate.",
            details={"vertex_ids": bad_sum[:50],
                     "sums": {str(int(v)): float(row_sums[v]) for v in bad_sum[:10]}},
        )

    return MeshData(vertices=vertices, faces=faces, topology=topology, weights=weights,
                    max_bones_per_vertex=int(weight_counts.max()))


def load_truth_angles(path: Path, skeleton: SkeletonData, frame_count: int) -> np.ndarray:
    _, rows = read_csv_rows(path, ["frame", "time_s", "joint_index", "joint_id", "rx", "ry", "rz"])
    angles = np.zeros((frame_count, len(skeleton.order), 3), dtype=np.float64)
    filled: set[tuple[int, str]] = set()
    for row_index, row in enumerate(rows):
        frame = int(_float(row["frame"], path=path, column="frame", row_index=row_index))
        joint_id = row["joint_id"].strip()
        joint_index = skeleton.joint_index(joint_id)
        if not 0 <= frame < frame_count:
            raise TruthDataError(f"Truth angle frame {frame} outside [0, {frame_count - 1}] in {path.name}.")
        key = (frame, joint_id)
        if key in filled:
            raise TruthDataError(f"Duplicate truth angles for {joint_id} frame {frame}.")
        filled.add(key)
        values = np.array([
            _float(row["rx"], path=path, column="rx", row_index=row_index),
            _float(row["ry"], path=path, column="ry", row_index=row_index),
            _float(row["rz"], path=path, column="rz", row_index=row_index),
        ])
        angles[frame, joint_index] = normalize_angles(values, skeleton.unit_record)
    expected = frame_count * len(skeleton.order)
    if len(filled) != expected:
        raise TruthDataError(
            f"Truth angles for {path.name}: expected {expected} frame-joint rows, found {len(filled)}.",
            details={"expected": expected, "found": len(filled)})
    return angles


def load_reference_vertices(path: Path, vertex_count: int, frame_count: int) -> np.ndarray:
    try:
        reference = np.load(path)
    except FileNotFoundError as exc:
        raise TruthDataError(f"Reference vertices file not found: {path}") from exc
    except (OSError, ValueError) as exc:
        raise TruthDataError(f"Cannot read reference vertices {path}: {exc}") from exc
    if reference.shape != (frame_count, vertex_count, 3):
        raise TruthDataError(
            f"Reference vertices shape {reference.shape} does not match expected "
            f"({frame_count}, {vertex_count}, 3).",
            details={"shape": list(reference.shape), "expected": [frame_count, vertex_count, 3]})
    return reference.astype(np.float64, copy=False)


def load_camera(root: Path) -> dict[str, Any]:
    camera = load_json(root / "camera.json")
    for key in ("eye_m", "target_m", "up", "fov_y_deg", "image_width", "image_height"):
        if key not in camera:
            raise InputFormatError(f"camera.json missing required key {key!r}.")
    if int(camera["image_width"]) <= 0 or int(camera["image_height"]) <= 0:
        raise InputFormatError("Camera image dimensions must be positive.")
    return camera


def load_dataset(data_dir: str | Path) -> Dataset:
    root = Path(data_dir)
    if not root.is_dir():
        raise InputFormatError(f"Data directory does not exist: {root}",
                               details={"path": str(root)})
    scene = load_json(root / "scene.json")
    units = build_unit_record(scene)
    config = dict(scene.get("pipeline", {}) or {})
    skeleton = load_skeleton(root, units)
    marker_map = load_marker_map(root, skeleton)
    mesh = load_mesh(root, skeleton)
    camera = load_camera(root)
    segments_payload = load_json(root / "segments.json")
    segments = segments_payload.get("segments")
    if not isinstance(segments, list) or not segments:
        raise InputFormatError("segments.json must contain a non-empty 'segments' list.")
    seen_segment_ids: set[str] = set()
    for segment in segments:
        segment_id = segment.get("segment_id")
        if not isinstance(segment_id, str) or segment_id in seen_segment_ids:
            raise InputFormatError(f"Invalid/duplicate segment id {segment_id!r} in segments.json.")
        seen_segment_ids.add(segment_id)
        for key in ("marker_file", "truth_angles_file", "reference_vertices_file"):
            if key not in segment or not (root / segment[key]).exists():
                raise InputFormatError(
                    f"Segment {segment_id} references missing {key}: {segment.get(key)!r}.")
    expected_path = root / "expected_defects.json"
    expected_defects = load_json(expected_path) if expected_path.exists() else {"defects": []}
    manifest_path = root / "generation_manifest.json"
    generation_manifest = load_json(manifest_path) if manifest_path.exists() else None
    return Dataset(root=root, scene=scene, config=config, units=units, skeleton=skeleton,
                   marker_map=marker_map, mesh=mesh, camera=camera, segments=segments,
                   expected_defects=expected_defects, generation_manifest=generation_manifest)


def load_segment_markers(dataset: Dataset, segment: dict[str, Any],
                         marker_file_override: str | Path | None = None) -> MarkerTrack:
    marker_path = Path(marker_file_override) if marker_file_override else dataset.path(segment["marker_file"])
    return load_marker_track(marker_path, dataset.marker_map, dataset.units,
                             segment["segment_id"])
