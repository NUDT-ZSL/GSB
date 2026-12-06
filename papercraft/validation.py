from __future__ import annotations

import math
from typing import Any

from .models import ValidationIssue


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(
        float(value)
    )


def _issue(
    code: str,
    message: str,
    element_type: str,
    element_id: str | None = None,
    severity: str = "error",
    details: dict[str, Any] | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        message=message,
        element_type=element_type,
        element_id=element_id,
        severity=severity,
        details=details or {},
    )


def _unordered_edge_pairs(vertex_ids: list[str]) -> set[frozenset[str]]:
    pairs: set[frozenset[str]] = set()
    count = len(vertex_ids)
    for index in range(count):
        pairs.add(frozenset({vertex_ids[index], vertex_ids[(index + 1) % count]}))
    return pairs


def validate_plan_data(data: Any) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    if not isinstance(data, dict):
        issues.append(_issue("ROOT_NOT_OBJECT", "展开图根节点必须是 JSON 对象。", "plan", None))
        return issues

    plan_id = data.get("plan_id")
    if not isinstance(plan_id, str) or not plan_id.strip():
        issues.append(_issue("PLAN_ID_MISSING", "缺少非空 plan_id。", "plan", None))
        plan_id = "<unknown>"

    vertices_raw = data.get("vertices")
    vertex_coords: dict[str, tuple[float, float]] = {}
    if not isinstance(vertices_raw, list) or not vertices_raw:
        issues.append(_issue("VERTICES_MISSING", "vertices 必须是非空数组。", "plan", plan_id))
    else:
        seen_vertex_ids: set[str] = set()
        for index, vertex in enumerate(vertices_raw):
            element_id = f"vertices[{index}]"
            if not isinstance(vertex, dict):
                issues.append(_issue("VERTEX_NOT_OBJECT", f"第 {index + 1} 个顶点不是对象。", "vertex", element_id))
                continue
            vertex_id = vertex.get("id")
            if not isinstance(vertex_id, str) or not vertex_id.strip():
                issues.append(_issue("VERTEX_ID_MISSING", f"第 {index + 1} 个顶点缺少 id。", "vertex", element_id))
                continue
            element_id = vertex_id
            if vertex_id in seen_vertex_ids:
                issues.append(
                    _issue(
                        "VERTEX_ID_DUPLICATE",
                        f"顶点编号 {vertex_id} 重复。",
                        "vertex",
                        vertex_id,
                    )
                )
            seen_vertex_ids.add(vertex_id)
            x_value, y_value = vertex.get("x"), vertex.get("y")
            if not _is_number(x_value) or not _is_number(y_value):
                issues.append(
                    _issue(
                        "VERTEX_COORD_INVALID",
                        f"顶点 {vertex_id} 的 x/y 坐标必须是有限数值。",
                        "vertex",
                        vertex_id,
                        details={"x": x_value, "y": y_value},
                    )
                )
            else:
                vertex_coords[vertex_id] = (float(x_value), float(y_value))

    faces_raw = data.get("faces")
    face_ids: set[str] = set()
    face_vertex_sets: dict[int, set[str]] = {}
    face_edge_sets: dict[int, set[frozenset[str]]] = {}
    if not isinstance(faces_raw, list) or not faces_raw:
        issues.append(_issue("FACES_MISSING", "faces 必须是非空数组。", "plan", plan_id))
    else:
        for face_index, face in enumerate(faces_raw):
            element_id = f"faces[{face_index}]"
            if not isinstance(face, dict):
                issues.append(_issue("FACE_NOT_OBJECT", f"第 {face_index + 1} 个折面不是对象。", "face", element_id))
                continue
            face_id = face.get("id")
            if not isinstance(face_id, str) or not face_id.strip():
                issues.append(_issue("FACE_ID_MISSING", f"折面下标 {face_index} 缺少 id。", "face", element_id))
                face_id = f"F_{face_index}"
            element_id = face_id
            if face_id in face_ids:
                issues.append(_issue("FACE_ID_DUPLICATE", f"折面编号 {face_id} 重复。", "face", face_id))
            face_ids.add(face_id)

            vertex_ids = face.get("vertex_ids")
            if not isinstance(vertex_ids, list) or len(vertex_ids) < 3 or not all(
                isinstance(item, str) for item in vertex_ids
            ):
                issues.append(
                    _issue(
                        "FACE_VERTICES_INVALID",
                        f"折面 {face_id} 的 vertex_ids 必须是至少 3 个字符串编号。",
                        "face",
                        face_id,
                    )
                )
                continue

            missing = [vertex_id for vertex_id in vertex_ids if vertex_id not in vertex_coords]
            if missing:
                issues.append(
                    _issue(
                        "FACE_VERTEX_REF_MISSING",
                        f"折面 {face_id} 引用了不存在的顶点：{', '.join(missing)}。",
                        "face",
                        face_id,
                        details={"missing_vertices": missing},
                    )
                )

            if face.get("color") is None:
                issues.append(
                    _issue(
                        "FACE_COLOR_MISSING",
                        f"折面 {face_id} 缺少 color，将使用默认颜色。",
                        "face",
                        face_id,
                        severity="warning",
                    )
                )
            texture = face.get("texture")
            if texture is not None and not isinstance(texture, dict):
                issues.append(
                    _issue(
                        "FACE_TEXTURE_INVALID",
                        f"折面 {face_id} 的 texture 必须是对象。",
                        "face",
                        face_id,
                        severity="warning",
                    )
                )

            if len(set(vertex_ids)) < 3:
                issues.append(_issue("FACE_DEGENERATE", f"折面 {face_id} 的顶点重复导致退化。", "face", face_id))
            else:
                area_twice = 0.0
                for index, vertex_id in enumerate(vertex_ids):
                    next_id = vertex_ids[(index + 1) % len(vertex_ids)]
                    if vertex_id in vertex_coords and next_id in vertex_coords:
                        x1, y1 = vertex_coords[vertex_id]
                        x2, y2 = vertex_coords[next_id]
                        area_twice += x1 * y2 - x2 * y1
                if abs(area_twice) < 1e-10:
                    issues.append(_issue("FACE_AREA_ZERO", f"折面 {face_id} 的展开面积为零。", "face", face_id))

            face_vertex_sets[face_index] = set(vertex_ids)
            face_edge_sets[face_index] = _unordered_edge_pairs(vertex_ids)

    creases_raw = data.get("creases")
    crease_ids: set[str] = set()
    crease_by_id: dict[str, dict[str, Any]] = {}
    if creases_raw is not None and not isinstance(creases_raw, list):
        issues.append(_issue("CREASES_INVALID", "creases 必须是数组。", "crease", "creases"))
    elif isinstance(creases_raw, list):
        for crease_index, crease in enumerate(creases_raw):
            element_id = f"creases[{crease_index}]"
            if not isinstance(crease, dict):
                issues.append(_issue("CREASE_NOT_OBJECT", f"第 {crease_index + 1} 条折线不是对象。", "crease", element_id))
                continue
            crease_id = crease.get("id")
            if not isinstance(crease_id, str) or not crease_id.strip():
                issues.append(_issue("CREASE_ID_MISSING", f"折线下标 {crease_index} 缺少 id。", "crease", element_id))
                continue
            element_id = crease_id
            if crease_id in crease_ids:
                issues.append(_issue("CREASE_ID_DUPLICATE", f"折线编号 {crease_id} 重复。", "crease", crease_id))
            crease_ids.add(crease_id)
            crease_by_id[crease_id] = crease

            vertex_a = crease.get("vertex_a")
            vertex_b = crease.get("vertex_b")
            if vertex_a not in vertex_coords:
                issues.append(_issue("CREASE_VERTEX_A_MISSING", f"折线 {crease_id} 的起点 {vertex_a} 不存在。", "crease", crease_id))
            if vertex_b not in vertex_coords:
                issues.append(_issue("CREASE_VERTEX_B_MISSING", f"折线 {crease_id} 的终点 {vertex_b} 不存在。", "crease", crease_id))
            if isinstance(vertex_a, str) and isinstance(vertex_b, str) and vertex_a == vertex_b:
                issues.append(_issue("CREASE_EDGE_DEGENERATE", f"折线 {crease_id} 的两个端点相同。", "crease", crease_id))

            for side in ("face_a", "face_b"):
                face_index = crease.get(side)
                if not isinstance(face_index, int) or isinstance(face_index, bool):
                    issues.append(
                        _issue(
                            "CREASE_FACE_INDEX_INVALID",
                            f"折线 {crease_id} 的 {side} 必须是折面下标整数。",
                            "crease",
                            crease_id,
                            details={"value": face_index},
                        )
                    )
                elif face_index < 0 or face_index >= len(faces_raw or []):
                    issues.append(
                        _issue(
                            "CREASE_FACE_INDEX_OUT_OF_RANGE",
                            f"折线 {crease_id} 引用的折面下标 {face_index} 不存在（共有 {len(faces_raw or [])} 个折面）。",
                            "crease",
                            crease_id,
                            details={"face_index": face_index, "face_count": len(faces_raw or [])},
                        )
                    )
                else:
                    edge_key = frozenset({vertex_a, vertex_b})
                    if edge_key not in face_edge_sets.get(face_index, set()):
                        issues.append(
                            _issue(
                                "CREASE_EDGE_NOT_ON_FACE",
                                f"折线 {crease_id} 的端点边不属于折面下标 {face_index} 的多边形边。",
                                "crease",
                                crease_id,
                            )
                        )

    connections_raw = data.get("connections")
    connection_ids: set[str] = set()
    connection_by_id: dict[str, dict[str, Any]] = {}
    if not isinstance(connections_raw, list) or not connections_raw:
        issues.append(_issue("CONNECTIONS_MISSING", "connections 必须是非空数组。", "connection", plan_id))
    else:
        for connection_index, connection in enumerate(connections_raw):
            element_id = f"connections[{connection_index}]"
            if not isinstance(connection, dict):
                issues.append(_issue("CONNECTION_NOT_OBJECT", f"第 {connection_index + 1} 条连接边不是对象。", "connection", element_id))
                continue
            connection_id = connection.get("id")
            if not isinstance(connection_id, str) or not connection_id.strip():
                issues.append(
                    _issue(
                        "CONNECTION_ID_MISSING",
                        f"连接边下标 {connection_index} 缺少编号。",
                        "connection",
                        element_id,
                    )
                )
                connection_id = f"E_{connection_index}"
            element_id = connection_id
            if connection_id in connection_ids:
                issues.append(
                    _issue(
                        "CONNECTION_ID_DUPLICATE",
                        f"连接边编号 {connection_id} 重复；编号必须唯一。",
                        "connection",
                        connection_id,
                        details={"connection_index": connection_index},
                    )
                )
            connection_ids.add(connection_id)
            connection_by_id[connection_id] = connection

            face_indices: dict[str, int | None] = {}
            for side in ("face_a", "face_b"):
                face_index = connection.get(side)
                face_indices[side] = face_index if isinstance(face_index, int) and not isinstance(face_index, bool) else None
                if not isinstance(face_index, int) or isinstance(face_index, bool):
                    issues.append(
                        _issue(
                            "CONNECTION_FACE_INDEX_INVALID",
                            f"连接边 {connection_id} 的 {side} 必须是折面下标整数。",
                            "connection",
                            connection_id,
                            details={"value": face_index},
                        )
                    )
                elif face_index < 0 or face_index >= len(faces_raw or []):
                    issues.append(
                        _issue(
                            "CONNECTION_FACE_REF_OUT_OF_RANGE",
                            f"连接边 {connection_id} 引用的折面下标 {face_index} 不存在（折面下标范围 0..{max(len(faces_raw or []) - 1, 0)}）。",
                            "connection",
                            connection_id,
                            details={"face_index": face_index, "face_count": len(faces_raw or [])},
                        )
                    )

            fa, fb = face_indices["face_a"], face_indices["face_b"]
            if fa is not None and fb is not None and fa == fb:
                issues.append(
                    _issue(
                        "CONNECTION_SAME_FACE",
                        f"连接边 {connection_id} 的两个折面下标均为 {fa}，连接边必须属于两个不同折面。",
                        "connection",
                        connection_id,
                    )
                )

            angle_range = connection.get("angle_range")
            if not isinstance(angle_range, list) or len(angle_range) != 2:
                issues.append(
                    _issue(
                        "ANGLE_RANGE_INVALID",
                        f"连接边 {connection_id} 的 angle_range 必须是 [下限, 上限]。",
                        "connection",
                        connection_id,
                        details={"value": angle_range},
                    )
                )
            elif not (_is_number(angle_range[0]) and _is_number(angle_range[1])):
                issues.append(
                    _issue(
                        "ANGLE_RANGE_NUMBER_INVALID",
                        f"连接边 {connection_id} 的角度上下限必须是有限数值。",
                        "connection",
                        connection_id,
                        details={"value": angle_range},
                    )
                )
            else:
                low, high = float(angle_range[0]), float(angle_range[1])
                if low > high:
                    issues.append(
                        _issue(
                            "ANGLE_RANGE_REVERSED",
                            f"连接边 {connection_id} 的折叠角度范围上下限颠倒：[{low:g}, {high:g}]，应为下限 <= 上限。",
                            "connection",
                            connection_id,
                            details={"angle_min": low, "angle_max": high},
                        )
                    )
                elif low == high:
                    issues.append(
                        _issue(
                            "ANGLE_RANGE_DEGENERATE",
                            f"连接边 {connection_id} 的折叠角度范围退化：上下限均为 {low:g}，区间宽度必须大于 0。",
                            "connection",
                            connection_id,
                            details={"angle_min": low, "angle_max": high},
                        )
                    )
                if low < 0 or high > 180:
                    issues.append(
                        _issue(
                            "ANGLE_RANGE_PHYSICAL_OUT_OF_DOMAIN",
                            f"连接边 {connection_id} 的角度范围 [{low:g}, {high:g}] 超出本工具约定的无符号折叠角域 [0, 180] 度。",
                            "connection",
                            connection_id,
                            severity="warning",
                        )
                    )

            crease_id = connection.get("crease_id")
            if crease_id is not None and crease_id not in crease_ids:
                issues.append(
                    _issue(
                        "CONNECTION_CREASE_MISSING",
                        f"连接边 {connection_id} 引用的折线 {crease_id} 不存在。",
                        "connection",
                        connection_id,
                    )
                )

            edge_a = connection.get("edge_a", [])
            edge_b = connection.get("edge_b", [])
            for edge_name, edge_value in (("edge_a", edge_a), ("edge_b", edge_b)):
                if edge_value is not None and (
                    not isinstance(edge_value, list)
                    or len(edge_value) != 2
                    or not all(isinstance(item, str) for item in edge_value)
                ):
                    issues.append(
                        _issue(
                            "CONNECTION_EDGE_FORMAT_INVALID",
                            f"连接边 {connection_id} 的 {edge_name} 必须是两个顶点编号。",
                            "connection",
                            connection_id,
                        )
                    )
                elif isinstance(edge_value, list) and len(edge_value) == 2:
                    missing = [item for item in edge_value if item not in vertex_coords]
                    if missing:
                        issues.append(
                            _issue(
                                "CONNECTION_EDGE_VERTEX_MISSING",
                                f"连接边 {connection_id} 的 {edge_name} 引用不存在顶点：{', '.join(missing)}。",
                                "connection",
                                connection_id,
                            )
                        )

            endpoint_pairs = connection.get("endpoint_pairs", [])
            if endpoint_pairs is not None:
                if not isinstance(endpoint_pairs, list) or len(endpoint_pairs) != 2:
                    issues.append(
                        _issue(
                            "ENDPOINT_PAIRS_INVALID",
                            f"连接边 {connection_id} 的 endpoint_pairs 必须包含两组端点配对。",
                            "connection",
                            connection_id,
                        )
                    )
                else:
                    for pair_index, pair in enumerate(endpoint_pairs):
                        if (
                            not isinstance(pair, list)
                            or len(pair) != 2
                            or not all(isinstance(item, str) for item in pair)
                        ):
                            issues.append(
                                _issue(
                                    "ENDPOINT_PAIR_FORMAT_INVALID",
                                    f"连接边 {connection_id} 第 {pair_index + 1} 组端点配对格式错误。",
                                    "connection",
                                    connection_id,
                                )
                            )
                            continue
                        vertex_a, vertex_b = pair
                        if vertex_a not in vertex_coords:
                            issues.append(
                                _issue("ENDPOINT_PAIR_A_MISSING", f"连接边 {connection_id} 配对端点 {vertex_a} 不存在。", "connection", connection_id)
                            )
                        if vertex_b not in vertex_coords:
                            issues.append(
                                _issue("ENDPOINT_PAIR_B_MISSING", f"连接边 {connection_id} 配对端点 {vertex_b} 不存在。", "connection", connection_id)
                            )
                        if fa is not None and vertex_a not in face_vertex_sets.get(fa, set()):
                            issues.append(
                                _issue(
                                    "ENDPOINT_PAIR_FACE_A_MISMATCH",
                                    f"连接边 {connection_id} 的 A 侧端点 {vertex_a} 不属于折面下标 {fa}。",
                                    "connection",
                                    connection_id,
                                )
                            )
                        if fb is not None and vertex_b not in face_vertex_sets.get(fb, set()):
                            issues.append(
                                _issue(
                                    "ENDPOINT_PAIR_FACE_B_MISMATCH",
                                    f"连接边 {connection_id} 的 B 侧端点 {vertex_b} 不属于折面下标 {fb}。",
                                    "connection",
                                    connection_id,
                                )
                            )

    for crease in creases_raw if isinstance(creases_raw, list) else []:
        if not isinstance(crease, dict):
            continue
        crease_id = crease.get("id")
        linked_connection = crease.get("connection_id")
        if isinstance(crease_id, str) and linked_connection is not None:
            if linked_connection not in connection_ids:
                issues.append(
                    _issue(
                        "CREASE_CONNECTION_MISSING",
                        f"折线 {crease_id} 标注的连接边 {linked_connection} 不存在。",
                        "crease",
                        crease_id,
                    )
                )
            else:
                connection = connection_by_id.get(linked_connection, {})
                if connection.get("crease_id") not in (None, crease_id):
                    issues.append(
                        _issue(
                            "CREASE_CONNECTION_LINK_MISMATCH",
                            f"折线 {crease_id} 与连接边 {linked_connection} 的 crease_id 双向引用不一致。",
                            "crease",
                            crease_id,
                        )
                    )

    if isinstance(faces_raw, list) and isinstance(connections_raw, list):
        hinge_graph: dict[int, set[int]] = {index: set() for index in range(len(faces_raw))}
        for connection in connections_raw:
            if not isinstance(connection, dict) or connection.get("type", "hinge") != "hinge":
                continue
            fa, fb = connection.get("face_a"), connection.get("face_b")
            if isinstance(fa, int) and isinstance(fb, int) and 0 <= fa < len(faces_raw) and 0 <= fb < len(faces_raw):
                hinge_graph[fa].add(fb)
                hinge_graph[fb].add(fa)
        if faces_raw and hinge_graph:
            seen = {0}
            queue = [0]
            while queue:
                current = queue.pop()
                for neighbor in hinge_graph[current]:
                    if neighbor not in seen:
                        seen.add(neighbor)
                        queue.append(neighbor)
            disconnected = sorted(set(hinge_graph) - seen)
            if disconnected:
                issues.append(
                    _issue(
                        "FOLD_GRAPH_DISCONNECTED",
                        f"以折线连接关系构建的折叠图未覆盖折面下标：{', '.join(map(str, disconnected))}；无法从根折面逐级生成。",
                        "connection",
                        plan_id,
                        details={"disconnected_face_indices": disconnected},
                    )
                )

    return issues


def has_errors(issues: list[ValidationIssue]) -> bool:
    return any(issue.severity == "error" for issue in issues)
