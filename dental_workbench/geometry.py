from __future__ import annotations

from dataclasses import dataclass
import numpy as np

from .mesher import PatchMesh


@dataclass
class CombinedMesh:
    vertices: np.ndarray
    faces: np.ndarray
    face_patch_ids: list[str]
    face_local_ids: np.ndarray
    face_sources: list[tuple[str, int]]
    vertex_source_patches: dict[int, tuple[str, ...]]
    local_to_global: dict[str, np.ndarray]
    patch_meshes: dict[str, PatchMesh]


def _vertex_key(point: np.ndarray) -> tuple[float, float, float]:
    return (
        round(float(point[0]), 9),
        round(float(point[1]), 9),
        round(float(point[2]), 9),
    )


def combine_patch_meshes(patch_meshes: dict[str, PatchMesh]) -> CombinedMesh:
    vertex_map: dict[tuple[float, float, float], int] = {}
    vertices: list[np.ndarray] = []
    source_patches: dict[int, list[str]] = {}
    local_to_global: dict[str, np.ndarray] = {}
    faces: list[tuple[int, int, int]] = []
    face_sources: list[tuple[str, int]] = []
    for patch_id in sorted(patch_meshes):
        mesh = patch_meshes[patch_id]
        mapping = np.empty(len(mesh.vertices), dtype=np.int64)
        for local_index, point in enumerate(mesh.vertices):
            key = _vertex_key(point)
            global_index = vertex_map.get(key)
            if global_index is None:
                global_index = len(vertices)
                vertex_map[key] = global_index
                vertices.append(np.asarray(point, dtype=float))
                source_patches[global_index] = []
            mapping[local_index] = global_index
            if patch_id not in source_patches[global_index]:
                source_patches[global_index].append(patch_id)
        local_to_global[patch_id] = mapping
        for local_index, triangle in enumerate(mesh.faces):
            faces.append(tuple(int(mapping[i]) for i in triangle))
            face_sources.append((patch_id, local_index))
    return CombinedMesh(
        vertices=np.asarray(vertices, dtype=float),
        faces=np.asarray(faces, dtype=np.int64),
        face_patch_ids=[source[0] for source in face_sources],
        face_local_ids=np.asarray([source[1] for source in face_sources], dtype=np.int32),
        face_sources=face_sources,
        vertex_source_patches={
            index: tuple(sorted(ids)) for index, ids in source_patches.items()
        },
        local_to_global=local_to_global,
        patch_meshes=patch_meshes,
    )


def _segment_triangle_points(
    p: np.ndarray,
    q: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    c: np.ndarray,
    tolerance: float,
) -> list[np.ndarray]:
    direction = q - p
    e1 = b - a
    e2 = c - a
    h = np.cross(direction, e2)
    determinant = float(np.dot(e1, h))
    if abs(determinant) < 1.0e-14:
        return []
    inverse = 1.0 / determinant
    s = p - a
    u = float(np.dot(s, h)) * inverse
    if u < -tolerance or u > 1.0 + tolerance:
        return []
    qvec = np.cross(s, e1)
    v = float(np.dot(direction, qvec)) * inverse
    if v < -tolerance or u + v > 1.0 + tolerance:
        return []
    t = float(np.dot(e2, qvec)) * inverse
    if t < -tolerance or t > 1.0 + tolerance:
        return []
    return [p + t * direction]


def _project_to_2d(points: np.ndarray, axis: int) -> np.ndarray:
    keep = [index for index in range(3) if index != axis]
    return points[:, keep]


def _clip_polygon(subject: np.ndarray, clip: np.ndarray) -> np.ndarray:
    def inside(point, a, b):
        return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]) >= -1.0e-12

    def line_intersection(p1, p2, a, b):
        x1, y1 = p1
        x2, y2 = p2
        x3, y3 = a
        x4, y4 = b
        denominator = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(denominator) < 1.0e-15:
            return p2
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denominator
        return np.array([x1 + t * (x2 - x1), y1 + t * (y2 - y1)])

    output = [np.asarray(point, dtype=float) for point in subject]
    clip_points = [np.asarray(point, dtype=float) for point in clip]
    for i in range(len(clip_points)):
        if not output:
            break
        a = clip_points[i]
        b = clip_points[(i + 1) % len(clip_points)]
        input_points = output
        output = []
        previous = input_points[-1]
        for current in input_points:
            current_inside = inside(current, a, b)
            previous_inside = inside(previous, a, b)
            if current_inside:
                if not previous_inside:
                    output.append(line_intersection(previous, current, a, b))
                output.append(current)
            elif previous_inside:
                output.append(line_intersection(previous, current, a, b))
            previous = current
    return np.asarray(output, dtype=float)


def _polygon_area(points: np.ndarray) -> float:
    if len(points) < 3:
        return 0.0
    x = points[:, 0]
    y = points[:, 1]
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) * 0.5)


def _point_on_segment(point: np.ndarray, a: np.ndarray, b: np.ndarray, tolerance: float) -> bool:
    ab = b - a
    length_squared = float(np.dot(ab, ab))
    if length_squared < 1.0e-18:
        return float(np.linalg.norm(point - a)) <= tolerance
    ratio = float(np.dot(point - a, ab) / length_squared)
    if ratio < -tolerance or ratio > 1.0 + tolerance:
        return False
    closest = a + ratio * ab
    return float(np.linalg.norm(point - closest)) <= tolerance


def triangles_intersect(
    first: np.ndarray,
    second: np.ndarray,
    first_ids: tuple[int, int, int],
    second_ids: tuple[int, int, int],
    tolerance: float = 1.0e-8,
) -> bool:
    """Actual geometric triangle-triangle intersection test.

    Shared boundary contact is excluded; crossing interiors or crossing
    non-adjacent edges are reported.
    """
    common_ids = set(first_ids) & set(second_ids)
    if len(common_ids) == 3:
        return False
    n1 = np.cross(first[1] - first[0], first[2] - first[0])
    n2 = np.cross(second[1] - second[0], second[2] - second[0])
    scale = max(
        float(np.linalg.norm(first[1] - first[0])),
        float(np.linalg.norm(second[1] - second[0])),
        1.0,
    )
    plane_tolerance = tolerance * scale
    coplanar = abs(
        float(
            np.dot(n1 / max(np.linalg.norm(n1), 1e-20), second[0] - first[0])
        )
    ) <= plane_tolerance
    common_points = [first[list(first_ids).index(index)] for index in common_ids]

    if coplanar:
        axis = int(np.argmax(np.abs(n1)))
        a2 = _project_to_2d(first, axis)
        b2 = _project_to_2d(second, axis)
        overlap = _clip_polygon(a2, b2)
        area = _polygon_area(overlap)
        if area <= tolerance * scale * scale:
            return False
        return True

    # Two non-coplanar triangles that share an edge can only meet along that
    # edge; any interior contact would require a fold in the surface.
    if len(common_ids) == 2:
        return False

    points: list[np.ndarray] = []
    for edge_start, edge_end in (
        (first[0], first[1]),
        (first[1], first[2]),
        (first[2], first[0]),
    ):
        points.extend(_segment_triangle_points(edge_start, edge_end, second[0], second[1], second[2], tolerance))
    for edge_start, edge_end in (
        (second[0], second[1]),
        (second[1], second[2]),
        (second[2], second[0]),
    ):
        points.extend(_segment_triangle_points(edge_start, edge_end, first[0], first[1], first[2], tolerance))
    if not points:
        return False
    if common_ids:
        common_edges = []
        if len(common_ids) == 2:
            ids = list(common_ids)
            common_edges.append((first[list(first_ids).index(ids[0])], first[list(first_ids).index(ids[1])]))
        for point in points:
            only_contact = False
            for shared in common_points:
                if float(np.linalg.norm(point - shared)) <= tolerance:
                    only_contact = True
                    break
            if not only_contact:
                for a, b in common_edges:
                    if _point_on_segment(point, a, b, tolerance):
                        only_contact = True
                        break
            if not only_contact:
                return True
        return False
    return True


def detect_self_intersections(
    mesh: CombinedMesh,
    tolerance: float = 1.0e-8,
    bin_size: float = 0.10,
) -> list[dict]:
    triangle_points = mesh.vertices[mesh.faces]
    minimum = np.min(triangle_points, axis=1) - tolerance
    maximum = np.max(triangle_points, axis=1) + tolerance
    bins: dict[tuple[int, int, int], list[int]] = {}
    for face_index, (lo, hi) in enumerate(zip(minimum, maximum)):
        cell_low = np.floor(lo / bin_size).astype(int)
        cell_high = np.floor(hi / bin_size).astype(int)
        for x in range(cell_low[0], cell_high[0] + 1):
            for y in range(cell_low[1], cell_high[1] + 1):
                for z in range(cell_low[2], cell_high[2] + 1):
                    bins.setdefault((x, y, z), []).append(face_index)
    candidate_pairs: set[tuple[int, int]] = set()
    for face_indices in bins.values():
        if len(face_indices) < 2:
            continue
        ordered = sorted(face_indices)
        for index in range(len(ordered)):
            for other_index in range(index + 1, len(ordered)):
                candidate_pairs.add((ordered[index], ordered[other_index]))
    violations: list[dict] = []
    for first_index, second_index in sorted(candidate_pairs):
        if float(np.max(minimum[first_index] - maximum[second_index])) > 0.0:
            continue
        if float(np.max(minimum[second_index] - maximum[first_index])) > 0.0:
            continue
        first_ids = tuple(int(x) for x in mesh.faces[first_index])
        second_ids = tuple(int(x) for x in mesh.faces[second_index])
        if triangles_intersect(
            triangle_points[first_index],
            triangle_points[second_index],
            first_ids,
            second_ids,
            tolerance=tolerance,
        ):
            first_source = mesh.face_sources[first_index]
            second_source = mesh.face_sources[second_index]
            violations.append(
                {
                    "patch_id": first_source[0],
                    "face_id": int(first_source[1]),
                    "global_face_id": int(first_index),
                    "intersects_patch_id": second_source[0],
                    "intersects_face_id": int(second_source[1]),
                    "global_intersects_face_id": int(second_index),
                    "kind": "self_intersection",
                }
            )
    return violations


def mesh_hash(mesh: CombinedMesh) -> str:
    import hashlib

    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(mesh.vertices, dtype=np.float64).tobytes())
    digest.update(np.ascontiguousarray(mesh.faces, dtype=np.int64).tobytes())
    for patch_id in sorted(mesh.patch_meshes):
        patch = mesh.patch_meshes[patch_id]
        digest.update(np.ascontiguousarray(patch.face_levels, dtype=np.int32).tobytes())
        digest.update(np.ascontiguousarray(patch.face_chord_errors, dtype=np.float64).tobytes())
    return digest.hexdigest()
