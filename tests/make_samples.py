"""Generate deterministic local sample inputs for the workbench.

Produces:

* data/mesh/anonymous_dental_crown.npz / .obj / *_features.csv / feature_dictionary.json
  - an anonymous synthetic dental crown surface on a 6x5 vertex grid with
    four cusp bumps, a central groove and six geometry-derived features;
* data/synthetic/overlap_windows.npz + data/config/overlap_config.json
  - a tiny N=11 / W=4 / S=3 overlapping case with exact tie values and a
    tail block (used by the E_GRAD fault drill and clamp checks);
* data/malformed/ bad meshes/feature files + cases.json catalog for E_MESH.

Run:  python tests/make_samples.py
"""

import csv
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")

FEATURE_NAMES = [
    "curv_mean_proxy",
    "curv_gauss_proxy",
    "normal_z",
    "mean_edge_length",
    "cusp_height_norm",
    "local_area",
]
FEATURE_DESCRIPTIONS = [
    "高度场拉普拉斯均值曲率代理量",
    "u/v 二阶差分乘积的高斯曲率代理量",
    "面加权顶点法向的 z 分量",
    "顶点关联边的平均长度",
    "归一化牙冠高度（尖峰高度）",
    "顶点关联三角面面积之和",
]


def _gauss2(u, v, cu, cv, sigma):
    return np.exp(-((u - cu) ** 2 + (v - cv) ** 2) / (2.0 * sigma ** 2))


def build_crown(rows=6, cols=5):
    """Return vertices (N,3), faces (F,3) and features (N,6)."""
    vertices = []
    z_grid = np.zeros((rows, cols), dtype=np.float64)
    for r in range(rows):
        v = r / (rows - 1)
        for c in range(cols):
            u = c / (cols - 1)
            x = (u - 0.5) * 1.70
            y = (v - 0.5) * 1.25 + 0.18 * ((u - 0.5) * 2.0) ** 2
            z = 0.85
            z += 0.46 * _gauss2(u, v, 0.30, 0.30, 0.13)
            z += 0.40 * _gauss2(u, v, 0.70, 0.30, 0.13)
            z += 0.52 * _gauss2(u, v, 0.30, 0.70, 0.14)
            z += 0.44 * _gauss2(u, v, 0.70, 0.70, 0.14)
            z -= 0.20 * np.exp(-((u - 0.5) ** 2) / (2 * 0.05 ** 2)) * \
                np.exp(-((v - 0.5) ** 2) / (2 * 0.42 ** 2))
            z -= 0.22 * ((v - 0.5) * 2.0) ** 2
            z += 0.012 * np.sin(7.0 * u + 2.0) * np.cos(6.0 * v)
            z_grid[r, c] = z
            vertices.append([x, y, z])
    vertices = np.asarray(vertices, dtype=np.float64)

    faces = []
    for r in range(rows - 1):
        for c in range(cols - 1):
            a = r * cols + c
            b = a + 1
            d = (r + 1) * cols + c
            e = d + 1
            faces.append([a, b, e])
            faces.append([a, e, d])
    faces = np.asarray(faces, dtype=np.int64)

    features = _geometry_features(vertices, faces, z_grid, rows, cols)
    return vertices, faces, features


def _geometry_features(vertices, faces, z_grid, rows, cols):
    n = vertices.shape[0]
    # Face normals / areas.
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    normals = cross / np.maximum(np.linalg.norm(cross, axis=1, keepdims=True), 1e-12)

    normal_z = np.zeros(n)
    local_area = np.zeros(n)
    for fi, face in enumerate(faces):
        for vi in face:
            normal_z[vi] += normals[fi, 2] * areas[fi]
            local_area[vi] += areas[fi]
    normal_z /= np.maximum(local_area, 1e-12)

    # Incident edges and lengths.
    edge_lengths = [[] for _ in range(n)]
    seen_edges = set()
    for face in faces:
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            key = (min(int(a), int(b)), max(int(a), int(b)))
            if key in seen_edges:
                continue
            seen_edges.add(key)
            length = float(np.linalg.norm(vertices[a] - vertices[b]))
            edge_lengths[a].append(length)
            edge_lengths[b].append(length)
    mean_edge_length = np.array([np.mean(lens) if lens else 0.0 for lens in edge_lengths])

    z = vertices[:, 2]
    # Neighbour z mean via grid adjacency (row-major grid).
    lap = np.zeros(n)
    gauss_proxy = np.zeros(n)
    for r in range(rows):
        for c in range(cols):
            i = r * cols + c
            neigh = []
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                rr, cc = r + dr, c + dc
                if 0 <= rr < rows and 0 <= cc < cols:
                    neigh.append(z_grid[rr, cc])
            lap[i] = (np.mean(neigh) - z_grid[r, c]) if neigh else 0.0
            z_u = z_grid[r, min(c + 1, cols - 1)] - 2 * z_grid[r, c] + z_grid[r, max(c - 1, 0)]
            z_v = z_grid[min(r + 1, rows - 1), c] - 2 * z_grid[r, c] + z_grid[max(r - 1, 0), c]
            gauss_proxy[i] = z_u * z_v

    z_norm = (z - z.min()) / max(z.max() - z.min(), 1e-12)
    features = np.stack(
        [lap * 4.0, gauss_proxy * 3.0, normal_z, mean_edge_length, z_norm, local_area],
        axis=1,
    )
    return features.astype(np.float64)


def write_obj(path, vertices, faces, header_lines=()):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("# Anonymous synthetic dental crown mesh\n")
        handle.write("# Generated by tests/make_samples.py for the pool workbench\n")
        for line in header_lines:
            handle.write(f"# {line}\n")
        for x, y, z in vertices:
            handle.write(f"v {x:.6f} {y:.6f} {z:.6f}\n")
        for face in faces:
            handle.write(f"f {int(face[0]) + 1} {int(face[1]) + 1} {int(face[2]) + 1}\n")


def write_features_csv(path, features, names=FEATURE_NAMES, include_id=False):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        header = (["vertex_id"] if include_id else []) + list(names)
        writer.writerow(header)
        for i, row in enumerate(features):
            prefix = [i] if include_id else []
            writer.writerow(prefix + [f"{float(v):.6f}" for v in row])


def make_main_sample():
    mesh_dir = os.path.join(DATA, "mesh")
    os.makedirs(mesh_dir, exist_ok=True)
    vertices, faces, features = build_crown()

    np.savez(
        os.path.join(mesh_dir, "anonymous_dental_crown.npz"),
        vertices=vertices,
        faces=faces,
        features=features,
        feature_names=np.asarray(FEATURE_NAMES),
    )
    write_obj(
        os.path.join(mesh_dir, "anonymous_dental_crown.obj"),
        vertices,
        faces,
        header_lines=["6x5 parametric crown-like surface, row-major vertex order"],
    )
    write_features_csv(
        os.path.join(mesh_dir, "anonymous_dental_crown_features.csv"), features
    )
    with open(os.path.join(mesh_dir, "feature_dictionary.json"), "w", encoding="utf-8") as h:
        json.dump(
            {"feature_names": FEATURE_NAMES, "descriptions": FEATURE_DESCRIPTIONS,
             "vertex_order": "OBJ/NPZ row-major, 6 rows x 5 cols"},
            h, ensure_ascii=False, indent=2,
        )
    print(f"[ok] main crown sample: N={len(vertices)} F={len(faces)} D={features.shape[1]}")
    return vertices, faces, features


def make_synthetic():
    syn_dir = os.path.join(DATA, "synthetic")
    cfg_dir = os.path.join(DATA, "config")
    os.makedirs(syn_dir, exist_ok=True)
    os.makedirs(cfg_dir, exist_ok=True)
    n = 11
    vertices = np.stack(
        [np.arange(n) * 0.6, np.zeros(n), 0.1 * np.sin(np.arange(n) * 1.3)], axis=1
    )
    faces = np.stack([np.arange(0, n - 2), np.arange(1, n - 1), np.arange(2, n)], axis=1)
    features = np.array(
        [
            [3.0, 0.5], [1.0, 2.0], [4.0, 2.0], [1.0, 7.0],
            [5.0, 7.0], [9.0, 0.2], [2.0, 1.1], [6.0, 1.1],
            [5.0, 1.1], [3.0, 4.0], [5.0, 4.0],
        ],
        dtype=np.float64,
    )
    np.savez(
        os.path.join(syn_dir, "overlap_windows.npz"),
        vertices=vertices,
        faces=faces,
        features=features,
        feature_names=np.asarray(["digit_like_a", "tie_demo_b"]),
    )
    config = {
        "window_size": 4,
        "stride": 3,
        "pool_types": ["max", "avg"],
        "tolerance": 1e-10,
        "coordinate_mode": "start_grid",
        "clamp_edges": True,
        "primary_pool": "max",
        "upstream_seed": 42,
    }
    with open(os.path.join(cfg_dir, "overlap_config.json"), "w", encoding="utf-8") as h:
        json.dump(config, h, ensure_ascii=False, indent=2)
    print("[ok] synthetic overlap case: N=11 W=4 S=3 (ties + tail + clamp)")


def make_malformed(crown_features):
    bad_dir = os.path.join(DATA, "malformed")
    mesh_dir = os.path.join(DATA, "mesh")
    os.makedirs(bad_dir, exist_ok=True)

    # 1) Face index out of range: first face references OBJ index 100 (N=30).
    vertices, faces, _ = build_crown()
    bad_faces = faces.copy()
    bad_faces[0] = [0, 1, 98]  # zero-based 98 -> OBJ 1-based 99? we override below
    # Write OBJ manually so the bad raw token is exactly 100.
    bad_obj = os.path.join(bad_dir, "bad_face_index.obj")
    with open(bad_obj, "w", encoding="utf-8") as h:
        h.write("# Malformed fixture: face #1 slot 3 references index 100 (N=30)\n")
        for x, y, z in vertices:
            h.write(f"v {x:.6f} {y:.6f} {z:.6f}\n")
        for fi, face in enumerate(faces):
            if fi == 0:
                h.write(f"f {int(face[0]) + 1} {int(face[1]) + 1} 100\n")
            else:
                h.write(f"f {int(face[0]) + 1} {int(face[1]) + 1} {int(face[2]) + 1}\n")
    write_features_csv(os.path.join(bad_dir, "bad_face_features.csv"), crown_features)

    # 2) Feature CSV with one row short (29 rows vs 30 vertices).
    write_features_csv(
        os.path.join(bad_dir, "bad_rows_features.csv"), crown_features[:-1]
    )

    # 3) Ragged feature CSV: row 6 has an extra column.
    ragged_path = os.path.join(bad_dir, "bad_width_features.csv")
    with open(ragged_path, "w", encoding="utf-8", newline="") as h:
        writer = csv.writer(h)
        writer.writerow(FEATURE_NAMES)
        for i, row in enumerate(crown_features):
            values = [f"{float(v):.6f}" for v in row]
            if i == 5:
                values.append("9.999")
            writer.writerow(values)

    # 4) Config demanding 7 feature columns while the sample has 6.
    with open(os.path.join(bad_dir, "bad_dim_config.json"), "w", encoding="utf-8") as h:
        json.dump(
            {"window_size": 8, "stride": 4, "pool_types": ["max", "avg"],
             "feature_dim": 7, "tolerance": 1e-9},
            h, ensure_ascii=False, indent=2,
        )

    catalog = {
        "description": "E_MESH validation fixtures; paths are relative to data/.",
        "cases": [
            {
                "id": "face_index_out_of_range",
                "mesh_file": "malformed/bad_face_index.obj",
                "features_file": "malformed/bad_face_features.csv",
                "expect_code": "E_MESH",
                "expect_contains": ["面 #1", "第 3 个顶点槽位", "100", "N=30"],
            },
            {
                "id": "feature_row_count_mismatch",
                "mesh_file": "mesh/anonymous_dental_crown.obj",
                "features_file": "malformed/bad_rows_features.csv",
                "expect_code": "E_MESH",
                "expect_contains": ["顶点数与特征行数不一致", "N=30", "29"],
            },
            {
                "id": "feature_row_width_mismatch",
                "mesh_file": "mesh/anonymous_dental_crown.obj",
                "features_file": "malformed/bad_width_features.csv",
                "expect_code": "E_MESH",
                "expect_contains": ["第 7 行", "对应顶点 v5", "7 个特征列", "6 列"],
            },
            {
                "id": "feature_dim_config_mismatch",
                "mesh_file": "mesh/anonymous_dental_crown.npz",
                "feature_dim": 7,
                "expect_code": "E_MESH",
                "expect_contains": ["特征维度不符", "逐顶点特征为 6 列", "要求 7"],
            },
        ],
    }
    with open(os.path.join(bad_dir, "cases.json"), "w", encoding="utf-8") as h:
        json.dump(catalog, h, ensure_ascii=False, indent=2)
    print("[ok] malformed E_MESH fixtures + cases.json catalog")


def main():
    os.makedirs(DATA, exist_ok=True)
    _vertices, _faces, features = make_main_sample()
    make_synthetic()
    make_malformed(features)
    print("样本生成完成。入口清单: data/inputs_manifest.json")


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    main()
