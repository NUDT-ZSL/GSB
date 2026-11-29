from __future__ import annotations

from collections import Counter
import math
import unittest

import numpy as np

from camp_teaching.evaluation import evaluate_project
from camp_teaching.sample import generate_project
from camp_teaching.validation import validate_project


CATEGORY_PRIORITY = {
    "tent_body": 0,
    "support_pole": 1,
    "campground_slope": 2,
    "tree_rock_obstacle": 3,
}
CAUSE_PRIORITY = {
    **CATEGORY_PRIORITY,
    "outside_field_of_view": 4,
    "duration_over_budget": 5,
}


def _rotation_matrix(degrees):
    rx, ry, rz = np.deg2rad(np.asarray(degrees, dtype=np.float64))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    mx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], dtype=np.float64)
    my = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float64)
    mz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]], dtype=np.float64)
    return mz @ my @ mx


def _world_vertices(item):
    vertices = np.asarray(item["mesh"]["vertices"], dtype=np.float64)
    pose = item.get("pose", {})
    position = np.asarray(pose.get("position", [0, 0, 0]), dtype=np.float64)
    return vertices @ _rotation_matrix(
        pose.get("rotation_deg", [0, 0, 0])
    ).T + position


def _terrain_triangles(project):
    terrain = project["terrain"]
    origin = np.asarray(terrain["origin"], dtype=np.float64)
    spacing = np.asarray(terrain["cell_size"], dtype=np.float64)
    heights = np.asarray(terrain["heights"], dtype=np.float64)
    rows, columns = heights.shape
    vertices = np.asarray(
        [
            [
                origin[0] + column * spacing[0],
                origin[1] + heights[row, column],
                origin[2] + row * spacing[1],
            ]
            for row in range(rows)
            for column in range(columns)
        ],
        dtype=np.float64,
    )
    triangles = []
    for row in range(rows - 1):
        for column in range(columns - 1):
            p00 = row * columns + column
            p10, p01 = p00 + 1, p00 + columns
            p11 = p01 + 1
            if terrain.get("diagonal", "p00_p11") == "p00_p11":
                triangles.extend(
                    [vertices[[p00, p10, p11]], vertices[[p00, p11, p01]]]
                )
            else:
                triangles.extend(
                    [vertices[[p00, p10, p01]], vertices[[p10, p11, p01]]]
                )
    return np.asarray(triangles, dtype=np.float64)


def _build_geometry(project):
    geometry = []
    for item in project["equipment"]:
        category = item["category"]
        blocks = item.get("blocks_view", category in ("tent_body", "support_pole"))
        if blocks:
            vertices = _world_vertices(item)
            for triangle in item["mesh"]["triangles"]:
                geometry.append((category, vertices[np.asarray(triangle)]))
    for item in project.get("obstacles", []):
        vertices = _world_vertices(item)
        for triangle in item["mesh"]["triangles"]:
            geometry.append(("tree_rock_obstacle", vertices[np.asarray(triangle)]))
    for triangle in _terrain_triangles(project):
        geometry.append(("campground_slope", triangle))
    return geometry


def _intersect_triangle(origin, direction, triangle, distance, epsilon):
    v0, v1, v2 = triangle
    edge0, edge1 = v1 - v0, v2 - v0
    normal = np.cross(edge0, edge1)
    denominator = float(np.dot(normal, direction))
    if abs(denominator) <= 1e-12:
        return None
    t = float(np.dot(normal, v0 - origin) / denominator)
    if t <= epsilon or t >= distance - epsilon:
        return None
    point = origin + direction * t
    q = point - v0
    d00 = float(np.dot(edge0, edge0))
    d01 = float(np.dot(edge0, edge1))
    d11 = float(np.dot(edge1, edge1))
    determinant = d00 * d11 - d01 * d01
    if abs(determinant) <= 1e-15:
        return None
    d20 = float(np.dot(q, edge0))
    d21 = float(np.dot(q, edge1))
    u = (d11 * d20 - d01 * d21) / determinant
    v = (d00 * d21 - d01 * d20) / determinant
    if u < -epsilon or v < -epsilon or u + v > 1.0 + epsilon:
        return None
    return t


def _first_blocker(origin, target, geometry, epsilon=1e-6):
    delta = target - origin
    distance = float(np.linalg.norm(delta))
    if distance <= 1e-15:
        return None
    direction = delta / distance
    hits = []
    for category, triangle in geometry:
        t = _intersect_triangle(origin, direction, triangle, distance, epsilon)
        if t is not None:
            hits.append((t, CATEGORY_PRIORITY[category], category))
    if not hits:
        return None
    return min(hits)[2]


def _in_fov(camera, point, epsilon=1e-9):
    position = np.asarray(camera["position"], dtype=np.float64)
    target = np.asarray(camera["target"], dtype=np.float64)
    up = np.asarray(camera.get("up", [0, 1, 0]), dtype=np.float64)
    forward = target - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    true_up = np.cross(right, forward)
    delta = np.asarray(point, dtype=np.float64) - position
    distance = np.linalg.norm(delta)
    direction = delta / distance
    depth = float(np.dot(direction, forward))
    if depth <= epsilon:
        return False
    half_vertical = math.tan(math.radians(float(camera["fov_deg"])) / 2.0)
    half_horizontal = half_vertical * float(camera.get("aspect", 16 / 9))
    return (
        abs(float(np.dot(direction, right))) <= depth * half_horizontal + epsilon
        and abs(float(np.dot(direction, true_up))) <= depth * half_vertical + epsilon
    )


def _sample_positions(step, ratio, project):
    trajectory = step["hand_trajectory"]
    input_ratio = np.asarray([point["time_ratio"] for point in trajectory])
    positions = np.asarray([point["position"] for point in trajectory])
    hand = np.asarray(
        [np.interp(ratio, input_ratio, positions[:, axis]) for axis in range(3)]
    )
    samples = [hand]
    equipment = {item["equipment_id"]: item for item in project["equipment"]}
    for operation in step["operation_points"]:
        equipment_id = operation.get("equipment_id")
        if equipment_id is None:
            samples.append(np.asarray(operation["position"], dtype=np.float64))
        else:
            transform = equipment[equipment_id]
            vertex = np.asarray(operation["local_position"], dtype=np.float64)
            pose = transform.get("pose", {})
            samples.append(
                _rotation_matrix(pose.get("rotation_deg", [0, 0, 0])) @ vertex
                + np.asarray(pose.get("position", [0, 0, 0]))
            )
    return samples


def _dominant_reason(reasons):
    blocked = [reason for reason in reasons if reason is not None]
    if not blocked:
        return None
    counts = Counter(blocked)
    return min(
        counts,
        key=lambda reason: (-counts[reason], CAUSE_PRIORITY.get(reason, 99), reason),
    )


class IndependentVisibilityTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project()
        validate_project(cls.project)
        cls.geometry = _build_geometry(cls.project)
        cls.result = evaluate_project(cls.project)
        cls.timeline = {
            item["step_id"]: item for item in cls.result["timeline"]["steps"]
        }

    def test_visibility_matches_independent_triangle_oracle(self) -> None:
        output = {
            (item["step_id"], item["camera_id"]): item
            for item in self.result["visibility"]["results"]
        }
        for step in self.project["steps"]:
            for camera in self.project["cameras"]:
                frame_reasons = []
                sample_reasons = []
                camera_position = np.asarray(camera["position"], dtype=np.float64)
                frame_count = self.timeline[step["step_id"]]["frame_count"]
                for frame_index in range(frame_count):
                    ratio = (frame_index + 0.5) / frame_count
                    reasons = []
                    for point in _sample_positions(step, ratio, self.project):
                        if not _in_fov(camera, point):
                            reasons.append("outside_field_of_view")
                            continue
                        reasons.append(
                            _first_blocker(
                                camera_position, point, self.geometry
                            )
                        )
                    sample_reasons.extend(reasons)
                    frame_reasons.append(_dominant_reason(reasons))
                blocked_frames = Counter(
                    reason for reason in frame_reasons if reason is not None
                )
                blocked_samples = Counter(
                    reason for reason in sample_reasons if reason is not None
                )
                actual = output[(step["step_id"], camera["camera_id"])]
                self.assertEqual(
                    actual["frame_blocker_counts"], dict(sorted(blocked_frames.items()))
                )
                self.assertEqual(
                    actual["sample_blocker_counts"],
                    dict(sorted(blocked_samples.items())),
                )
                expected_visible = sum(reason is None for reason in frame_reasons)
                self.assertEqual(actual["visible_frames"], expected_visible)
                ratio_value = expected_visible / frame_count
                visible_threshold = self.project["thresholds"]["visible_frame_ratio"]
                partial_threshold = self.project["thresholds"]["partial_frame_ratio"]
                if ratio_value >= visible_threshold:
                    expected_status = "visible"
                elif ratio_value >= partial_threshold:
                    expected_status = "partially_visible"
                else:
                    expected_status = "invisible"
                self.assertEqual(actual["status"], expected_status)

    def test_causes_are_only_emitted_for_non_visible_pairs(self) -> None:
        visible = {
            (item["step_id"], item["camera_id"])
            for item in self.result["visibility"]["results"]
            if item["status"] == "visible"
        }
        causes = {
            (item["step_id"], item["camera_id"])
            for item in self.result["visibility_causes"]
        }
        self.assertFalse(visible & causes)
        self.assertTrue(causes)
        for cause in self.result["visibility_causes"]:
            self.assertIsNotNone(cause["primary_cause"])
            self.assertIn("allocation_basis", cause)

    def test_cause_order_matches_independent_frame_allocation(self) -> None:
        visibility = {
            (item["step_id"], item["camera_id"]): item
            for item in self.result["visibility"]["results"]
        }
        causes = {
            (item["step_id"], item["camera_id"]): item
            for item in self.result["visibility_causes"]
        }
        for step in self.project["steps"]:
            timeline_step = self.timeline[step["step_id"]]
            for camera in self.project["cameras"]:
                key = (step["step_id"], camera["camera_id"])
                item = visibility[key]
                if item["status"] == "visible":
                    self.assertNotIn(key, causes)
                    continue
                weights = []
                for cause, blocked_frames in item["frame_blocker_counts"].items():
                    weights.append(
                        (
                            "occlusion",
                            cause,
                            round(blocked_frames / item["total_frames"], 8),
                        )
                    )
                excess = timeline_step["over_budget_frames"]
                if excess > 0:
                    weights.append(
                        (
                            "duration",
                            "duration_over_budget",
                            round(excess / item["total_frames"], 8),
                        )
                    )
                weights.sort(
                    key=lambda entry: (
                        -entry[2],
                        CAUSE_PRIORITY[entry[1]],
                        entry[1],
                    )
                )
                self.assertIn(key, causes)
                self.assertEqual(
                    causes[key]["primary_cause"], weights[0][1]
                )
                expected_secondary = weights[1][1] if len(weights) > 1 else None
                self.assertEqual(
                    causes[key]["secondary_cause"], expected_secondary
                )


if __name__ == "__main__":
    unittest.main()
