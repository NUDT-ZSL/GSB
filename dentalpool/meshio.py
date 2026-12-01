"""Read and validate anonymous dental mesh samples.

Supported local layouts (all referenced by ``data/inputs_manifest.json``):

* ``.npz`` bundle with ``vertices (N,3)``, ``faces (F,3)``,
  ``features (N,D)`` and optional ``feature_names``;
* Wavefront ``.obj`` (``v`` / triangular ``f`` lines) plus a header-less or
  headed per-vertex feature CSV (one row per vertex, same order);
* a manifest JSON that lists the files and the default config.

Every consistency failure raises :class:`MeshValidationError` (code
``E_MESH``) whose message names the concrete vertex / face slot / feature
column and whose ``details`` carry structured positions.
"""

import csv
import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .errors import MeshValidationError, WorkbenchError, E_INPUT


@dataclass
class MeshData:
    name: str
    vertices: np.ndarray          # (N, 3) float64
    faces: np.ndarray             # (F, 3) int64, zero-based
    features: np.ndarray          # (N, D) float64
    feature_names: List[str] = field(default_factory=list)
    source: str = ""
    obj_source: Optional[str] = None
    feature_source: Optional[str] = None

    @property
    def n_vertices(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def n_faces(self) -> int:
        return int(self.faces.shape[0])

    @property
    def feature_dim(self) -> int:
        return int(self.features.shape[1])

    def summary(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "obj_source": self.obj_source,
            "feature_source": self.feature_source,
            "n_vertices": self.n_vertices,
            "n_faces": self.n_faces,
            "feature_dim": self.feature_dim,
            "feature_names": list(self.feature_names),
        }


def resolve_path(base_dir: str, path: str) -> str:
    """Resolve a manifest-relative path; absolute paths are honoured."""
    if not path:
        raise WorkbenchError(E_INPUT, "清单中存在空路径")
    if os.path.isabs(path):
        return os.path.normpath(path)
    return os.path.normpath(os.path.join(base_dir, path))


def load_manifest(manifest_path: str) -> Dict[str, Any]:
    if not os.path.isfile(manifest_path):
        raise WorkbenchError(
            E_INPUT, f"输入清单不存在：{manifest_path}", {"path": manifest_path}
        )
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except json.JSONDecodeError as exc:
        raise WorkbenchError(
            E_INPUT,
            f"输入清单 JSON 解析失败：{manifest_path} 第 {exc.lineno} 行 "
            f"第 {exc.colno} 列：{exc.msg}",
            {"path": manifest_path, "line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(manifest, dict):
        raise WorkbenchError(E_INPUT, "输入清单必须是 JSON 对象", {"path": manifest_path})
    return manifest


def _parse_obj(path: str) -> Tuple[np.ndarray, np.ndarray, List[Dict[str, Any]]]:
    """Parse a triangular OBJ.

    Returns vertices (N,3), zero-based faces (F,3) and per-face provenance
    ``{"face_no": 1-based, "line_no":, "raw": [tokens]}`` for error reports.
    """
    vertices: List[List[float]] = []
    faces: List[List[int]] = []
    provenance: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError as exc:
        raise WorkbenchError(E_INPUT, f"无法读取 OBJ 文件 {path}: {exc}", {"path": path})

    for line_no, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        tag = parts[0]
        if tag == "v":
            if len(parts) < 4:
                raise MeshValidationError(
                    f"OBJ {path} 第 {line_no} 行顶点记录 `v` 至少需要 3 个坐标，"
                    f"实际只有 {len(parts) - 1} 个：{raw_line.strip()!r}",
                    {"file": path, "line": line_no, "kind": "obj_vertex_syntax"},
                )
            try:
                coords = [float(x) for x in parts[1:4]]
            except ValueError as exc:
                raise MeshValidationError(
                    f"OBJ {path} 第 {line_no} 行顶点坐标不是数值：{raw_line.strip()!r}",
                    {"file": path, "line": line_no, "kind": "obj_vertex_value"},
                ) from exc
            vertices.append(coords)
        elif tag == "f":
            tokens = parts[1:]
            if len(tokens) != 3:
                raise MeshValidationError(
                    f"OBJ {path} 第 {line_no} 行不是三角面（需要恰好 3 个顶点引用），"
                    f"实际 {len(tokens)} 个：{raw_line.strip()!r}",
                    {"file": path, "line": line_no, "kind": "obj_face_not_triangle"},
                )
            indices: List[int] = []
            for slot, token in enumerate(tokens, start=1):
                ref = token.split("/")[0]
                try:
                    idx = int(ref)
                except ValueError as exc:
                    raise MeshValidationError(
                        f"OBJ {path} 第 {line_no} 行面的第 {slot} 个顶点引用 "
                        f"{token!r} 不是整数索引",
                        {
                            "file": path,
                            "line": line_no,
                            "face_slot": slot,
                            "bad_token": token,
                            "kind": "obj_face_index_syntax",
                        },
                    ) from exc
                indices.append(idx)
            faces.append(indices)
            provenance.append(
                {
                    "face_no": len(faces),
                    "line_no": line_no,
                    "raw_tokens": list(tokens),
                    "raw_indices": list(indices),
                }
            )

    if not vertices:
        raise MeshValidationError(
            f"OBJ {path} 中没有任何 `v` 顶点记录", {"file": path, "kind": "empty_vertices"}
        )
    if not faces:
        raise MeshValidationError(
            f"OBJ {path} 中没有任何 `f` 三角面记录", {"file": path, "kind": "empty_faces"}
        )
    return (
        np.asarray(vertices, dtype=np.float64),
        np.asarray(faces, dtype=np.int64),
        provenance,
    )


def _parse_features_csv(path: str) -> Tuple[np.ndarray, List[str], List[int]]:
    """Parse a per-vertex feature CSV.

    The first row may be a header of feature names. A leading ``vertex_id`` /
    ``id`` column is detected and skipped. Returns features (R, D), names and
    the CSV line numbers of data rows.
    """
    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
    except OSError as exc:
        raise WorkbenchError(E_INPUT, f"无法读取特征 CSV {path}: {exc}", {"path": path})

    rows = [r for r in rows if any(cell.strip() for cell in r)]
    if not rows:
        raise MeshValidationError(
            f"特征文件 {path} 为空", {"file": path, "kind": "empty_features"}
        )

    header = rows[0]
    first_is_header = not _is_number(header[0])
    names: List[str] = []
    data_rows = rows
    data_line_hint: List[int] = []
    if first_is_header:
        names = [cell.strip() for cell in header]
        data_rows = rows[1:]
    else:
        names = [f"feature_{d}" for d in range(len(header))]

    leading_id = False
    if names and names[0].strip().lower() in ("vertex_id", "vertex", "id", "vid"):
        leading_id = True
        names = names[1:]

    matrix: List[List[float]] = []
    for row_offset, row in enumerate(data_rows):
        csv_line = row_offset + (2 if first_is_header else 1)
        cells = row[1:] if leading_id else row
        if leading_id:
            id_cell = row[0].strip()
            if not _is_number(id_cell):
                raise MeshValidationError(
                    f"特征文件 {path} 第 {csv_line} 行的 vertex_id 列不是数值：{id_cell!r}",
                    {"file": path, "line": csv_line, "kind": "feature_id_value"},
                )
        if len(cells) != len(names):
            raise MeshValidationError(
                f"特征文件 {path} 第 {csv_line} 行（按顶点顺序对应顶点 "
                f"v{row_offset}）有 {len(cells)} 个特征列，与表头/首行的 "
                f"{len(names)} 列不一致；首个错位特征列位置为第 "
                f"{min(len(cells), len(names)) + 1} 列（零基索引 "
                f"{min(len(cells), len(names))}）",
                {
                    "file": path,
                    "line": csv_line,
                    "vertex_index": row_offset,
                    "row_columns": len(cells),
                    "expected_columns": len(names),
                    "kind": "feature_row_width",
                },
            )
        values: List[float] = []
        for col, cell in enumerate(cells):
            try:
                value = float(cell)
            except ValueError as exc:
                raise MeshValidationError(
                    f"特征文件 {path} 第 {csv_line} 行第 {col + 1} 个特征列 "
                    f"（{names[col] if col < len(names) else f'col_{col}'}）"
                    f"不是数值：{cell!r}",
                    {
                        "file": path,
                        "line": csv_line,
                        "feature_column": col,
                        "feature_name": names[col] if col < len(names) else None,
                        "bad_value": cell,
                        "kind": "feature_value",
                    },
                ) from exc
            if not np.isfinite(value):
                raise MeshValidationError(
                    f"特征文件 {path} 第 {csv_line} 行第 {col + 1} 个特征列 "
                    f"（{names[col] if col < len(names) else f'col_{col}'}）"
                    f"含非有限值 {value}",
                    {
                        "file": path,
                        "line": csv_line,
                        "feature_column": col,
                        "feature_name": names[col] if col < len(names) else None,
                        "kind": "feature_nonfinite",
                    },
                )
            values.append(value)
        matrix.append(values)
        data_line_hint.append(csv_line)

    return np.asarray(matrix, dtype=np.float64), names, data_line_hint


def _is_number(token: str) -> bool:
    try:
        float(token.strip())
        return True
    except (ValueError, AttributeError):
        return False


def _load_npz_bundle(path: str) -> MeshData:
    try:
        bundle = np.load(path, allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise WorkbenchError(E_INPUT, f"无法读取 NPZ 网格包 {path}: {exc}", {"path": path})

    required = ("vertices", "faces", "features")
    missing = [key for key in required if key not in bundle]
    if missing:
        raise MeshValidationError(
            f"NPZ 网格包 {path} 缺少必需数组 {missing}（需要 vertices/faces/features）",
            {"file": path, "missing": missing, "kind": "npz_missing_arrays"},
        )
    vertices = np.asarray(bundle["vertices"], dtype=np.float64)
    faces = np.asarray(bundle["faces"])
    features = np.asarray(bundle["features"], dtype=np.float64)
    names: List[str] = []
    if "feature_names" in bundle:
        raw_names = bundle["feature_names"]
        names = [str(x) for x in np.asarray(raw_names).tolist()]
    name = os.path.splitext(os.path.basename(path))[0]
    mesh = MeshData(
        name=name,
        vertices=vertices,
        faces=faces,
        features=features,
        feature_names=names,
        source=path,
    )
    validate_mesh(mesh)
    if not mesh.feature_names:
        mesh.feature_names = [f"feature_{d}" for d in range(mesh.feature_dim)]
    return mesh


def load_mesh(
    mesh_path: str,
    features_path: Optional[str] = None,
    expected_feature_dim: Optional[int] = None,
    name: Optional[str] = None,
) -> MeshData:
    """Load a mesh from an ``.npz`` bundle or an ``.obj`` (+ optional CSV)."""
    if not os.path.isfile(mesh_path):
        raise WorkbenchError(E_INPUT, f"网格文件不存在：{mesh_path}", {"path": mesh_path})
    suffix = os.path.splitext(mesh_path)[1].lower()
    if suffix == ".npz":
        mesh = _load_npz_bundle(mesh_path)
        if expected_feature_dim is not None:
            _check_feature_dim(mesh, expected_feature_dim, source=mesh.source)
        return mesh

    if suffix != ".obj":
        raise WorkbenchError(
            E_INPUT,
            f"不支持的网格格式 {suffix!r}（支持 .npz 与 .obj）：{mesh_path}",
            {"path": mesh_path, "suffix": suffix},
        )

    vertices, raw_faces, provenance = _parse_obj(mesh_path)
    if features_path is None:
        candidate = os.path.splitext(mesh_path)[0] + "_features.csv"
        if os.path.isfile(candidate):
            features_path = candidate
    if features_path is None or not os.path.isfile(features_path):
        raise WorkbenchError(
            E_INPUT,
            f"OBJ 网格 {mesh_path} 未提供逐顶点特征 CSV（尝试过 "
            f"{os.path.splitext(mesh_path)[0] + '_features.csv'}）",
            {"obj": mesh_path, "features_csv": features_path},
        )
    features, names, _lines = _parse_features_csv(features_path)
    faces = _convert_obj_faces(raw_faces, vertices.shape[0], mesh_path, provenance)
    mesh = MeshData(
        name=name or os.path.splitext(os.path.basename(mesh_path))[0],
        vertices=vertices,
        faces=faces,
        features=features,
        feature_names=names,
        source=mesh_path,
        obj_source=mesh_path,
        feature_source=features_path,
    )
    validate_mesh(mesh)
    if expected_feature_dim is not None:
        _check_feature_dim(mesh, expected_feature_dim, source=features_path)
    if not mesh.feature_names:
        mesh.feature_names = [f"feature_{d}" for d in range(mesh.feature_dim)]
    return mesh


def _convert_obj_faces(
    raw_faces: np.ndarray, n_vertices: int, path: str, provenance: Sequence[Dict]
) -> np.ndarray:
    """Convert OBJ 1-based (possibly negative) indices to zero-based and check."""
    converted = np.empty_like(raw_faces, dtype=np.int64)
    for row, prov in enumerate(provenance):
        for slot in range(3):
            ref = int(raw_faces[row, slot])
            zero_based = ref - 1 if ref > 0 else n_vertices + ref
            if zero_based < 0 or zero_based >= n_vertices:
                raise MeshValidationError(
                    f"网格一致性校验失败：{path} 第 {prov['line_no']} 行 "
                    f"（面 #{prov['face_no']}，第 {slot + 1} 个顶点槽位）"
                    f"的索引 {ref} 越界；顶点数 N={n_vertices}，"
                    f"OBJ 合法 1-based 索引范围为 1..{n_vertices}"
                    f"（负索引可回溯到 { -n_vertices}..-1）。",
                    {
                        "kind": "face_index_out_of_range",
                        "file": path,
                        "line": prov["line_no"],
                        "face_number": prov["face_no"],
                        "face_row_zero_based": row,
                        "face_slot": slot + 1,
                        "raw_index": ref,
                        "converted_index": zero_based,
                        "vertex_count": n_vertices,
                        "valid_zero_based_range": [0, n_vertices - 1],
                    },
                )
            converted[row, slot] = zero_based
    return converted


def _check_feature_dim(mesh: MeshData, expected_dim: int, source: str) -> None:
    actual = mesh.feature_dim
    if actual != expected_dim:
        missing_col = expected_dim - 1 if expected_dim > actual else actual
        raise MeshValidationError(
            f"特征维度不符：{source} 的逐顶点特征为 {actual} 列（列索引 0..{actual - 1}），"
            f"配置/清单要求 {expected_dim} 维；首个不符的特征列位置为第 "
            f"{missing_col + 1} 列（零基索引 {missing_col}）。",
            {
                "kind": "feature_dim_mismatch",
                "source": source,
                "actual_dim": actual,
                "expected_dim": expected_dim,
                "first_bad_column_1based": missing_col + 1,
                "first_bad_column_zero_based": missing_col,
            },
        )


def validate_mesh(mesh: MeshData) -> None:
    """Cross-check vertex count, feature rows and face index ranges."""
    vertices = mesh.vertices
    if not isinstance(vertices, np.ndarray) or vertices.ndim != 2 or vertices.shape[1] != 3:
        raise MeshValidationError(
            f"顶点坐标数组形状必须是 (N, 3)，实际为 {getattr(vertices, 'shape', None)}",
            {"kind": "vertex_shape", "actual_shape": getattr(vertices, "shape", None)},
        )
    n_vertices = vertices.shape[0]
    if n_vertices == 0:
        raise MeshValidationError("顶点数为 0，无法执行窗口池化", {"kind": "empty_vertices"})
    bad_coord = np.argwhere(~np.isfinite(vertices))
    if bad_coord.size:
        vi, axis = bad_coord[0]
        raise MeshValidationError(
            f"顶点 #{int(vi)} 的第 {int(axis) + 1} 个坐标分量非有限值"
            f"（坐标={vertices[int(vi)].tolist()}）",
            {
                "kind": "vertex_nonfinite",
                "vertex_index": int(vi),
                "coordinate_axis": int(axis),
                "value": float(vertices[int(vi), int(axis)]),
            },
        )

    features = mesh.features
    if not isinstance(features, np.ndarray) or features.ndim != 2:
        raise MeshValidationError(
            f"逐顶点特征必须是二维数组 (N, D)，实际形状 "
            f"{getattr(features, 'shape', None)}",
            {"kind": "feature_shape", "actual_shape": getattr(features, "shape", None)},
        )
    if features.shape[0] != n_vertices:
        first_bad_vertex = min(features.shape[0], n_vertices)
        raise MeshValidationError(
            f"顶点数与特征行数不一致：顶点坐标有 N={n_vertices} 个"
            f"（顶点编号 0..{n_vertices - 1}），特征矩阵有 "
            f"{features.shape[0]} 行；首个错位位置在第 {first_bad_vertex + 1} 行"
            f"（零基顶点索引 {first_bad_vertex}）。",
            {
                "kind": "vertex_feature_count_mismatch",
                "vertex_count": n_vertices,
                "feature_rows": int(features.shape[0]),
                "first_mismatch_row_1based": first_bad_vertex + 1,
                "first_mismatch_vertex_index": first_bad_vertex,
            },
        )
    bad_feat = np.argwhere(~np.isfinite(features))
    if bad_feat.size:
        vi, col = bad_feat[0]
        name = mesh.feature_names[int(col)] if int(col) < len(mesh.feature_names) else None
        raise MeshValidationError(
            f"顶点 #{int(vi)} 的特征第 {int(col) + 1} 列"
            f"（{name or f'feature_{col}'}）含非有限值 "
            f"{features[int(vi), int(col)]}",
            {
                "kind": "feature_nonfinite",
                "vertex_index": int(vi),
                "feature_column": int(col),
                "feature_name": name,
                "value": float(features[int(vi), int(col)]),
            },
        )

    faces = mesh.faces
    if not isinstance(faces, np.ndarray) or faces.ndim != 2 or faces.shape[1] != 3:
        raise MeshValidationError(
            f"面索引数组形状必须是 (F, 3)，实际为 {getattr(faces, 'shape', None)}",
            {"kind": "face_shape", "actual_shape": getattr(faces, "shape", None)},
        )
    if faces.dtype.kind not in ("i", "u"):
        if np.all(np.equal(np.mod(faces.astype(np.float64), 1), 0)):
            faces = faces.astype(np.int64)
            mesh.faces = faces
        else:
            raise MeshValidationError(
                "面索引必须是整数，发现非整数值", {"kind": "face_index_type"}
            )
    for face_row in range(faces.shape[0]):
        for slot in range(3):
            idx = int(faces[face_row, slot])
            if idx < 0 or idx >= n_vertices:
                raise MeshValidationError(
                    f"面 #{face_row + 1}（零基行 {face_row}）的第 {slot + 1} 个"
                    f"顶点索引 {idx} 越界；顶点数 N={n_vertices}，"
                    f"合法范围 0..{n_vertices - 1}。",
                    {
                        "kind": "face_index_out_of_range",
                        "face_number": face_row + 1,
                        "face_row_zero_based": face_row,
                        "face_slot": slot + 1,
                        "index": idx,
                        "vertex_count": n_vertices,
                        "valid_range": [0, n_vertices - 1],
                    },
                )


def load_dataset(manifest_path: str) -> Tuple[MeshData, Dict[str, Any], str]:
    """Load the manifest, its mesh and its default config path.

    Returns ``(mesh, manifest, manifest_dir)``. Config is loaded separately by
    the engine so callers can override parameters for reruns.
    """
    manifest = load_manifest(manifest_path)
    manifest_dir = os.path.dirname(os.path.abspath(manifest_path))

    mesh_spec = manifest.get("mesh") or {}
    mesh_file = mesh_spec.get("file") or manifest.get("mesh_file")
    if not mesh_file:
        raise WorkbenchError(
            E_INPUT,
            "清单缺少 `mesh.file`（或顶层 `mesh_file`）",
            {"manifest": manifest_path},
        )
    mesh_path = resolve_path(manifest_dir, mesh_file)
    features_file = (
        mesh_spec.get("features")
        or mesh_spec.get("features_csv")
        or manifest.get("features_csv")
    )
    features_path = resolve_path(manifest_dir, features_file) if features_file else None
    expected_dim = mesh_spec.get("feature_dim")
    mesh = load_mesh(
        mesh_path,
        features_path=features_path,
        expected_feature_dim=expected_dim,
        name=manifest.get("name"),
    )
    if not mesh.feature_names and mesh_spec.get("feature_names"):
        mesh.feature_names = list(mesh_spec["feature_names"])
        if len(mesh.feature_names) != mesh.feature_dim:
            raise MeshValidationError(
                f"清单声明的 feature_names 数量 {len(mesh.feature_names)} 与特征维度 "
                f"{mesh.feature_dim} 不符（特征列位置：第 {mesh.feature_dim + 1} 列）",
                {"kind": "feature_names_mismatch",
                 "declared": len(mesh.feature_names), "actual_dim": mesh.feature_dim},
            )
    return mesh, manifest, manifest_dir


def default_config_path(manifest: Dict[str, Any], manifest_dir: str) -> Optional[str]:
    config_spec = manifest.get("config") or {}
    rel = config_spec.get("file") or manifest.get("config_file")
    if not rel:
        return None
    return resolve_path(manifest_dir, rel)
