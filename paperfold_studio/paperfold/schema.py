"""Dataset schema and requirement-1 validation.

Validation is deliberately *collecting*: every problem found is appended to
an error list tagged with the offending fold-line / connection-edge / facet
identifier and a machine-readable code.  A dataset with any error is refused
before topology construction or solving.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import load_json


class ValidationRejected(RuntimeError):
    def __init__(self, report: "ValidationReport"):
        self.report = report
        super().__init__(
            f"validation rejected with {report.error_count} error(s)"
        )


@dataclass
class ValidationReport:
    ok: bool
    errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return len(self.errors)

    def add(
        self,
        code: str,
        target_kind: str,
        target_id: Any,
        reason: str,
        **details: Any,
    ) -> None:
        entry: dict[str, Any] = {
            "code": code,
            "target_kind": target_kind,
            "target_id": target_id,
            "reason": reason,
        }
        entry.update(details)
        self.errors.append(entry)
        self.ok = False

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "error_count": self.error_count, "errors": self.errors}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _as_vec3(value: Any) -> np.ndarray | None:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if not all(_is_number(item) for item in value):
        return None
    return np.array([float(item) for item in value], dtype=np.float64)


def resolve_facet_ref(ref: Any, facets: list[dict[str, Any]]) -> int | None:
    """Resolve a connection-edge ``facet`` reference to a facet index.

    Accepts either the facet id (string) or its zero-based index (int).
    Returns ``None`` when the reference does not exist.
    """
    if isinstance(ref, bool):
        return None
    if isinstance(ref, int):
        return ref if 0 <= ref < len(facets) else None
    if isinstance(ref, str):
        for index, facet in enumerate(facets):
            if str(facet.get("id")) == ref:
                return index
        if ref.lstrip("-").isdigit():
            index = int(ref)
            return index if 0 <= index < len(facets) else None
    return None


def validate_dataset(raw: dict[str, Any]) -> ValidationReport:
    report = ValidationReport(ok=True)

    for key in ("vertices", "facets", "fold_lines", "connection_edges", "targets", "screen"):
        if key not in raw:
            report.add("E_FIELD_MISSING", "dataset", key, f"missing top-level field '{key}'")
    if not report.ok and report.error_count >= 6:
        return report

    # ---- vertices -------------------------------------------------------
    vertices = raw.get("vertices", [])
    vertex_ids: dict[str, int] = {}
    if not isinstance(vertices, list) or not vertices:
        report.add("E_VERTICES_EMPTY", "vertices", None, "vertices must be a non-empty list")
        vertices = []
    for index, vertex in enumerate(vertices):
        if not isinstance(vertex, dict):
            report.add("E_VERTEX_SHAPE", "vertex", index, "vertex must be an object with id/x/y")
            continue
        vid = vertex.get("id")
        if vid is None:
            report.add("E_VERTEX_ID_MISSING", "vertex", index, f"vertex at index {index} has no id")
            continue
        vid_str = str(vid)
        if vid_str in vertex_ids:
            report.add("E_ID_DUPLICATE", "vertex", vid_str, "duplicate vertex id", first_index=vertex_ids[vid_str], index=index)
        else:
            vertex_ids[vid_str] = index
        if not (_is_number(vertex.get("x")) and _is_number(vertex.get("y"))):
            report.add("E_VERTEX_COORD", "vertex", vid_str, "vertex x/y must be finite numbers")

    def require_vertex(ref: Any, kind: str, owner_id: Any, field_name: str) -> bool:
        if ref is None or str(ref) not in vertex_ids:
            report.add(
                "E_VERTEX_REF",
                kind,
                owner_id,
                f"{field_name} references unknown vertex id {ref!r}",
                field=field_name,
                missing_ref=str(ref),
                known_vertex_ids=sorted(vertex_ids),
            )
            return False
        return True

    # ---- facets ---------------------------------------------------------
    facets = raw.get("facets", [])
    facet_ids: dict[str, int] = {}
    if not isinstance(facets, list) or not facets:
        report.add("E_FACETS_EMPTY", "facets", None, "facets must be a non-empty list of triangles")
        facets = []
    for index, facet in enumerate(facets):
        if not isinstance(facet, dict):
            report.add("E_FACET_SHAPE", "facet", index, "facet must be an object")
            continue
        fid = facet.get("id")
        if fid is None:
            report.add("E_FACET_ID_MISSING", "facet", index, f"facet at index {index} has no id")
            fid = f"__index_{index}"
        fid_str = str(fid)
        if fid_str in facet_ids:
            report.add("E_ID_DUPLICATE", "facet", fid_str, "duplicate facet id", index=index)
        else:
            facet_ids[fid_str] = index
        refs = facet.get("vertices")
        if not isinstance(refs, list) or len(refs) != 3:
            report.add(
                "E_FACET_VERTEX_COUNT",
                "facet",
                fid_str,
                f"facet must define exactly 3 vertices, got {refs!r}",
            )
            continue
        for position, ref in enumerate(refs):
            require_vertex(ref, "facet", fid_str, f"vertices[{position}]")
        if len({str(ref) for ref in refs}) != len(refs):
            report.add("E_FACET_VERTEX_DUP", "facet", fid_str, "facet references the same vertex more than once")

    # ---- connection edges ----------------------------------------------
    edges = raw.get("connection_edges", [])
    edge_ids: dict[str, int] = {}
    if not isinstance(edges, list) or not edges:
        report.add("E_EDGES_EMPTY", "connection_edge", None, "connection_edges must be a non-empty list")
        edges = []
    edge_lengths: dict[str, float] = {}
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            report.add("E_EDGE_SHAPE", "connection_edge", index, "connection edge must be an object")
            continue
        eid = edge.get("id")
        if eid is None:
            report.add("E_EDGE_ID_MISSING", "connection_edge", index, f"connection edge at index {index} has no id")
            eid = f"__edge_index_{index}"
        eid_str = str(eid)
        if eid_str in edge_ids:
            report.add("E_ID_DUPLICATE", "connection_edge", eid_str, "duplicate connection edge id", index=index)
        else:
            edge_ids[eid_str] = index
        v0_ok = require_vertex(edge.get("v0"), "connection_edge", eid_str, "v0")
        v1_ok = require_vertex(edge.get("v1"), "connection_edge", eid_str, "v1")
        if v0_ok and v1_ok and str(edge.get("v0")) == str(edge.get("v1")):
            report.add("E_EDGE_ZERO_LENGTH", "connection_edge", eid_str, "connection edge endpoints are the same vertex")
        refs = edge.get("facets")
        if not isinstance(refs, list) or not refs:
            report.add(
                "E_EDGE_FACET_REF",
                "connection_edge",
                eid_str,
                "connection edge must reference at least one facet index/id via 'facets'",
                known_facet_ids=[str(f.get("id")) for f in facets if isinstance(f, dict)],
            )
        else:
            for ref in refs:
                if resolve_facet_ref(ref, facets) is None:
                    report.add(
                        "E_EDGE_FACET_REF",
                        "connection_edge",
                        eid_str,
                        f"connection edge references non-existent facet index/id {ref!r}",
                        missing_ref=ref,
                        known_facet_ids=[str(f.get("id")) for f in facets if isinstance(f, dict)],
                    )
        declared = edge.get("orig_length_mm")
        if declared is not None:
            if not _is_number(declared) or float(declared) <= 0:
                report.add("E_EDGE_LENGTH", "connection_edge", eid_str, "orig_length_mm must be a positive finite number")
            elif v0_ok and v1_ok:
                p0 = np.array([vertices[vertex_ids[str(edge["v0"])]]["x"], vertices[vertex_ids[str(edge["v0"])]]["y"]])
                p1 = np.array([vertices[vertex_ids[str(edge["v1"])]]["x"], vertices[vertex_ids[str(edge["v1"])]]["y"]])
                analytic = float(np.hypot(*(p1 - p0)))
                edge_lengths[eid_str] = analytic
                if abs(analytic - float(declared)) > 1e-6 * max(1.0, analytic):
                    report.add(
                        "E_EDGE_LENGTH",
                        "connection_edge",
                        eid_str,
                        f"declared orig_length_mm={declared} disagrees with analytic coordinate length {analytic:.9f}",
                        declared_length=float(declared),
                        analytic_length=analytic,
                    )

    # ---- fold lines -----------------------------------------------------
    fold_lines = raw.get("fold_lines", [])
    fold_ids: dict[str, int] = {}
    if not isinstance(fold_lines, list) or not fold_lines:
        report.add("E_FOLDS_EMPTY", "fold_line", None, "fold_lines must be a non-empty list")
        fold_lines = []
    for index, line in enumerate(fold_lines):
        if not isinstance(line, dict):
            report.add("E_FOLD_SHAPE", "fold_line", index, "fold line must be an object")
            continue
        lid = line.get("id")
        if lid is None:
            report.add("E_FOLD_ID_MISSING", "fold_line", index, f"fold line at index {index} has no id")
            lid = f"__fold_index_{index}"
        lid_str = str(lid)
        if lid_str in fold_ids:
            report.add("E_ID_DUPLICATE", "fold_line", lid_str, "duplicate fold line id", index=index)
        else:
            fold_ids[lid_str] = index
        require_vertex(line.get("v0"), "fold_line", lid_str, "v0")
        require_vertex(line.get("v1"), "fold_line", lid_str, "v1")
        if line.get("v0") is not None and line.get("v1") is not None and str(line["v0"]) == str(line["v1"]):
            report.add("E_FOLD_ZERO_AXIS", "fold_line", lid_str, "fold line axis endpoints are identical")
        for field_name in ("facet_a", "facet_b"):
            ref = line.get(field_name)
            if ref is None or resolve_facet_ref(ref, facets) is None:
                report.add(
                    "E_FOLD_FACET_REF",
                    "fold_line",
                    lid_str,
                    f"{field_name} references non-existent facet {ref!r}",
                    field=field_name,
                    missing_ref=ref,
                    known_facet_ids=[str(f.get("id")) for f in facets if isinstance(f, dict)],
                )
        if line.get("facet_a") is not None and line.get("facet_b") is not None:
            ia = resolve_facet_ref(line.get("facet_a"), facets)
            ib = resolve_facet_ref(line.get("facet_b"), facets)
            if ia is not None and ib is not None and ia == ib:
                report.add("E_FOLD_SAME_FACET", "fold_line", lid_str, "fold line joins a facet to itself")
        low = line.get("min_deg")
        high = line.get("max_deg")
        if not (_is_number(low) and _is_number(high)):
            report.add("E_RANGE_VALUE", "fold_line", lid_str, "min_deg/max_deg must be finite numbers")
        else:
            low_f, high_f = float(low), float(high)
            if low_f > high_f:
                report.add(
                    "E_RANGE_ORDER",
                    "fold_line",
                    lid_str,
                    f"angle range is reversed: min_deg={low_f} > max_deg={high_f}",
                    min_deg=low_f,
                    max_deg=high_f,
                )
            elif low_f == high_f:
                report.add(
                    "E_RANGE_DEGENERATE",
                    "fold_line",
                    lid_str,
                    f"angle range is degenerate (min_deg == max_deg == {low_f})",
                    min_deg=low_f,
                    max_deg=high_f,
                )
        edge_ref = line.get("edge_id")
        if edge_ref is not None and str(edge_ref) not in edge_ids:
            report.add(
                "E_FOLD_EDGE_REF",
                "fold_line",
                lid_str,
                f"edge_id {edge_ref!r} does not reference a connection edge",
                missing_ref=str(edge_ref),
                known_edge_ids=sorted(edge_ids),
            )

    # ---- targets --------------------------------------------------------
    targets = raw.get("targets", [])
    target_ids: dict[str, int] = {}
    if not isinstance(targets, list) or not targets:
        report.add("E_TARGETS_EMPTY", "target", None, "targets must be a non-empty list")
        targets = []
    for index, target in enumerate(targets):
        if not isinstance(target, dict):
            report.add("E_TARGET_SHAPE", "target", index, "target must be an object")
            continue
        tid = target.get("id")
        if tid is None:
            report.add("E_TARGET_ID_MISSING", "target", index, f"target at index {index} has no id")
            tid = f"__target_index_{index}"
        tid_str = str(tid)
        if tid_str in target_ids:
            report.add("E_ID_DUPLICATE", "target", tid_str, "duplicate target id", index=index)
        else:
            target_ids[tid_str] = index
        facet_index = resolve_facet_ref(target.get("facet"), facets)
        if facet_index is None:
            report.add(
                "E_TARGET_FACET",
                "target",
                tid_str,
                f"target references non-existent facet {target.get('facet')!r}",
                missing_ref=target.get("facet"),
            )
        else:
            facet_vertex_ids = {str(v) for v in facets[facet_index].get("vertices", [])}
            if target.get("vertex") is None or str(target.get("vertex")) not in vertex_ids:
                require_vertex(target.get("vertex"), "target", tid_str, "vertex")
            elif str(target.get("vertex")) not in facet_vertex_ids:
                report.add(
                    "E_TARGET_VERTEX",
                    "target",
                    tid_str,
                    f"target vertex {target.get('vertex')!r} is not an endpoint of facet {facets[facet_index].get('id')}",
                    facet_id=str(facets[facet_index].get("id")),
                    facet_vertices=sorted(facet_vertex_ids),
                )
        position = _as_vec3(target.get("position_mm"))
        if position is None:
            report.add("E_TARGET_POSITION", "target", tid_str, "position_mm must be a [x, y, z] triple of finite numbers")

    # ---- screen ---------------------------------------------------------
    screen = raw.get("screen")
    if isinstance(screen, dict):
        origin = _as_vec3(screen.get("origin_mm", [0.0, 0.0, 0.0]))
        if origin is None:
            report.add("E_SCREEN_ORIGIN", "screen", screen.get("id"), "screen origin_mm must be a finite 3-vector")
        u = _as_vec3(screen.get("u"))
        v = _as_vec3(screen.get("v"))
        if u is None:
            report.add("E_SCREEN_BASIS", "screen", screen.get("id"), "screen u axis must be a finite 3-vector")
        if v is None:
            report.add("E_SCREEN_BASIS", "screen", screen.get("id"), "screen v axis must be a finite 3-vector")
        if u is not None and v is not None:
            u_norm = u / np.linalg.norm(u)
            v_norm = v / np.linalg.norm(v)
            if np.linalg.norm(np.cross(u_norm, v_norm)) < 1e-9:
                report.add("E_SCREEN_BASIS", "screen", screen.get("id"), "screen u and v axes are parallel")
            elif abs(float(np.dot(u_norm, v_norm))) > 1e-6:
                report.add(
                    "E_SCREEN_BASIS",
                    "screen",
                    screen.get("id"),
                    f"screen u/v axes must be orthogonal (dot={float(np.dot(u_norm, v_norm)):.3e})",
                )
            normal = _as_vec3(screen.get("normal"))
            if normal is not None:
                n_norm = normal / np.linalg.norm(normal)
                expected = np.cross(u_norm, v_norm)
                expected /= np.linalg.norm(expected)
                if abs(abs(float(np.dot(n_norm, expected))) - 1.0) > 1e-6:
                    report.add(
                        "E_SCREEN_NORMAL",
                        "screen",
                        screen.get("id"),
                        "screen normal must be parallel to u x v",
                    )
        for field_name in ("pixel_width", "pixel_height"):
            value = screen.get(field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                report.add("E_SCREEN_PIXELS", "screen", screen.get("id"), f"{field_name} must be a positive integer")
        for field_name in ("view_width_mm", "view_height_mm"):
            value = screen.get(field_name)
            if not _is_number(value) or float(value) <= 0:
                report.add("E_SCREEN_VIEW", "screen", screen.get("id"), f"{field_name} must be a positive number")
    else:
        report.add("E_SCREEN_SHAPE", "screen", None, "screen must be an object with projection plane parameters")

    # ---- occluders (optional but validated when present) ----------------
    for index, occluder in enumerate(raw.get("occluders", []) or []):
        if not isinstance(occluder, dict) or not occluder.get("id"):
            report.add("E_OCCLUDER_SHAPE", "occluder", index, "occluder must be an object with an id")
            continue
        if occluder.get("kind") not in {"box", "cylinder"}:
            report.add("E_OCCLUDER_KIND", "occluder", occluder.get("id"), "occluder kind must be 'box' or 'cylinder'")
        if _as_vec3(occluder.get("center_mm")) is None:
            report.add("E_OCCLUDER_CENTER", "occluder", occluder.get("id"), "center_mm must be a finite 3-vector")
        size = occluder.get("size_mm")
        if not (isinstance(size, list) and len(size) == 3 and all(_is_number(x) and float(x) > 0 for x in size)):
            report.add("E_OCCLUDER_SIZE", "occluder", occluder.get("id"), "size_mm must be a triple of positive numbers")

    return report


def load_and_validate(path: str | Path) -> tuple[dict[str, Any], ValidationReport]:
    raw = load_json(path)
    report = validate_dataset(raw)
    return raw, report
