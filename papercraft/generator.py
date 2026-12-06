from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

from .io_utils import dump_json

DEFAULT_SEED = 20261207


def _vertex(vertex_id: str, x: float, y: float) -> dict[str, Any]:
    return {"id": vertex_id, "x": float(x), "y": float(y)}


def _grid_vertices() -> list[dict[str, Any]]:
    coordinates = [
        ("V1_0", 1, 0),
        ("V2_0", 2, 0),
        ("V0_1", 0, 1),
        ("V1_1", 1, 1),
        ("V2_1", 2, 1),
        ("V3_1", 3, 1),
        ("V0_2", 0, 2),
        ("V1_2", 1, 2),
        ("V2_2", 2, 2),
        ("V3_2", 3, 2),
        ("V1_3", 1, 3),
        ("V2_3", 2, 3),
        ("V1_4", 1, 4),
        ("V2_4", 2, 4),
    ]
    return [_vertex(vid, x, y) for vid, x, y in coordinates]


def _texture(seed: int, face_index: int, *, phase: float = 0.0, kind: str = "grid") -> dict[str, Any]:
    return {
        "kind": kind,
        "scale": 4.0,
        "phase": phase,
        "angle_deg": 0.0,
        "line_width": 0.08,
        "line_color": "#263238",
        "accent": "#2f6fdb",
        "seed": seed + 1000 + face_index * 137,
        "continuity_mode": "seam_aligned_grid",
    }


def _cube_faces(seed: int) -> list[dict[str, Any]]:
    palette = [
        ("F0", "底面", "#f6ecd6"),
        ("F1", "左面", "#dcecff"),
        ("F2", "右面", "#e2f4e5"),
        ("F3", "背面", "#ffe6d9"),
        ("F4", "前面", "#ece4ff"),
        ("F5", "顶盖", "#dff6f4"),
    ]
    vertex_lists = [
        ["V1_1", "V2_1", "V2_2", "V1_2"],
        ["V0_1", "V1_1", "V1_2", "V0_2"],
        ["V2_1", "V3_1", "V3_2", "V2_2"],
        ["V1_2", "V2_2", "V2_3", "V1_3"],
        ["V1_0", "V2_0", "V2_1", "V1_1"],
        ["V1_3", "V2_3", "V2_4", "V1_4"],
    ]
    return [
        {
            "id": face_id,
            "name": name,
            "vertex_ids": vertex_ids,
            "color": color,
            "texture": _texture(seed, index),
        }
        for index, ((face_id, name, color), vertex_ids) in enumerate(zip(palette, vertex_lists))
    ]


def _connection(
    connection_id: str,
    face_a: int,
    face_b: int,
    pairs: list[list[str]],
    *,
    angle_min: float = 85.0,
    angle_max: float = 95.0,
    target_angle: float = 90.0,
    crease_id: str | None = None,
    kind: str = "hinge",
    fold_sign: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "id": connection_id,
        "type": kind,
        "face_a": face_a,
        "face_b": face_b,
        "crease_id": crease_id,
        "edge_a": [pair[0] for pair in pairs],
        "edge_b": [pair[1] for pair in pairs],
        "endpoint_pairs": pairs,
        "angle_range": [angle_min, angle_max],
        "target_angle": target_angle,
        "fold_sign": fold_sign,
        "note": note,
    }


def _cube_creases() -> list[dict[str, Any]]:
    return [
        {"id": "C-HL", "kind": "fold", "vertex_a": "V1_1", "vertex_b": "V1_2", "face_a": 0, "face_b": 1, "connection_id": "E-HL"},
        {"id": "C-HR", "kind": "fold", "vertex_a": "V2_1", "vertex_b": "V2_2", "face_a": 0, "face_b": 2, "connection_id": "E-HR"},
        {"id": "C-HT", "kind": "fold", "vertex_a": "V1_2", "vertex_b": "V2_2", "face_a": 0, "face_b": 3, "connection_id": "E-HT"},
        {"id": "C-HB", "kind": "fold", "vertex_a": "V1_1", "vertex_b": "V2_1", "face_a": 0, "face_b": 4, "connection_id": "E-HB"},
        {"id": "C-HC", "kind": "fold", "vertex_a": "V1_3", "vertex_b": "V2_3", "face_a": 3, "face_b": 5, "connection_id": "E-HC"},
    ]


def _cube_connections() -> list[dict[str, Any]]:
    hinges = [
        _connection("E-HL", 0, 1, [["V1_1", "V1_1"], ["V1_2", "V1_2"]], crease_id="C-HL", fold_sign=1),
        _connection("E-HR", 0, 2, [["V2_1", "V2_1"], ["V2_2", "V2_2"]], crease_id="C-HR", fold_sign=-1),
        _connection("E-HT", 0, 3, [["V1_2", "V1_2"], ["V2_2", "V2_2"]], crease_id="C-HT", fold_sign=1),
        _connection("E-HB", 0, 4, [["V1_1", "V1_1"], ["V2_1", "V2_1"]], crease_id="C-HB", fold_sign=-1),
        _connection("E-HC", 3, 5, [["V1_3", "V1_3"], ["V2_3", "V2_3"]], crease_id="C-HC", fold_sign=1),
    ]
    seams = [
        _connection(
            "E-S-RB",
            2,
            3,
            [["V3_2", "V2_3"], ["V2_2", "V2_2"]],
            kind="glue",
            note="右面与背面的边界连接边",
        ),
        _connection(
            "E-S-LB",
            1,
            3,
            [["V1_2", "V1_2"], ["V0_2", "V1_3"]],
            kind="glue",
            note="左面与背面的边界连接边",
        ),
        _connection(
            "E-S-RF",
            2,
            4,
            [["V2_1", "V2_1"], ["V3_1", "V2_0"]],
            kind="glue",
            note="右面与前面的边界连接边",
        ),
        _connection(
            "E-S-LF",
            1,
            4,
            [["V1_1", "V1_1"], ["V0_1", "V1_0"]],
            kind="glue",
            note="左面与前面的边界连接边",
        ),
        _connection(
            "E-S-RT",
            2,
            5,
            [["V3_1", "V2_4"], ["V3_2", "V2_3"]],
            kind="glue",
            note="右面与顶盖的边界连接边",
        ),
        _connection(
            "E-S-FT",
            4,
            5,
            [["V1_0", "V1_4"], ["V2_0", "V2_4"]],
            kind="glue",
            note="前面与顶盖的边界连接边",
        ),
        _connection(
            "E-S-LT",
            1,
            5,
            [["V0_2", "V1_3"], ["V0_1", "V1_4"]],
            kind="glue",
            note="左面与顶盖的边界连接边",
        ),
    ]
    return hinges + seams


def _cube_plan(plan_id: str, title: str, category: str, seed: int) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "generator": "papercraft.local-fixed-seed-generator",
        "seed": seed,
        "plan_id": plan_id,
        "title": title,
        "angle_convention": "unsigned angle between transformed face normals, degrees",
        "vertices": _grid_vertices(),
        "faces": _cube_faces(seed),
        "creases": _cube_creases(),
        "connections": _cube_connections(),
        "ground_truth": {
            "category": category,
            "generator_seed": seed,
            "expected_valid": True,
            "true_fold_angles": {
                connection["id"]: 90.0 for connection in _cube_connections()
            },
            "expected_closure_failures": [],
            "expected_angle_violations": [],
            "expected_texture_breaks": [],
            "note": "标准十字立方体展开图：5 条内部折线铰链 + 7 条边界配对连接边。",
        },
    }


def _normal_sample(seed: int) -> dict[str, Any]:
    return _cube_plan(
        "PC-NORMAL-001",
        "闭合正常：十字立方体纸模基准",
        "closed_normal",
        seed,
    )


def _ref_out_of_range_sample(seed: int) -> dict[str, Any]:
    plan = _cube_plan(
        "PC-REF-002",
        "连接边引用越界：E-HL 指向不存在的折面下标 9",
        "connection_reference_out_of_range",
        seed,
    )
    for connection in plan["connections"]:
        if connection["id"] == "E-HL":
            connection["face_b"] = 9
            connection["note"] = "人工构造：引用下标 9，而只有 0..5 六个折面"
    plan["ground_truth"].update(
        {
            "expected_valid": False,
            "expected_error_codes": [
                "CONNECTION_FACE_REF_OUT_OF_RANGE",
                "FOLD_GRAPH_DISCONNECTED",
            ],
            "expected_error_element_ids": ["E-HL"],
            "note": "校验必须拒绝生成，并按连接边 E-HL 输出越界原因。",
        }
    )
    return plan


def _angle_over_limit_sample(seed: int) -> dict[str, Any]:
    vertices = [
        _vertex("V_0_0", 0, 0),
        _vertex("V_2_0", 2, 0),
        _vertex("V_3_0", 3, 0),
        _vertex("V_4_0", 4, 0),
        _vertex("V_0_1", 0, 1),
        _vertex("V_2_1", 2, 1),
        _vertex("V_3_1", 3, 1),
        _vertex("V_4_1", 4, 1),
    ]
    faces = [
        {"id": "F_A", "name": "A面", "vertex_ids": ["V_0_0", "V_2_0", "V_2_1", "V_0_1"], "color": "#f6ecd6", "texture": _texture(seed, 0)},
        {"id": "F_B", "name": "B面", "vertex_ids": ["V_2_0", "V_3_0", "V_3_1", "V_2_1"], "color": "#dcecff", "texture": _texture(seed, 1)},
        {"id": "F_C", "name": "C面", "vertex_ids": ["V_3_0", "V_4_0", "V_4_1", "V_3_1"], "color": "#e2f4e5", "texture": _texture(seed, 2)},
    ]
    creases = [
        {"id": "C-A1", "kind": "fold", "vertex_a": "V_2_0", "vertex_b": "V_2_1", "face_a": 0, "face_b": 1, "connection_id": "E-A1"},
        {"id": "C-A2", "kind": "fold", "vertex_a": "V_3_0", "vertex_b": "V_3_1", "face_a": 1, "face_b": 2, "connection_id": "E-A2"},
    ]
    connections = [
        _connection(
            "E-A1",
            0,
            1,
            [["V_2_0", "V_2_0"], ["V_2_1", "V_2_1"]],
            angle_min=70.0,
            angle_max=100.0,
            target_angle=120.0,
            crease_id="C-A1",
            fold_sign=-1,
            note="人工构造：真实设计折叠角 120 度，超出 [70,100]",
        ),
        _connection(
            "E-A2",
            1,
            2,
            [["V_3_0", "V_3_0"], ["V_3_1", "V_3_1"]],
            angle_min=80.0,
            angle_max=100.0,
            target_angle=90.0,
            crease_id="C-A2",
            fold_sign=1,
        ),
    ]
    return {
        "schema_version": "1.0",
        "generator": "papercraft.local-fixed-seed-generator",
        "seed": seed,
        "plan_id": "PC-ANGLE-003",
        "title": "折叠角度超限：三段折线链 E-A1 实际 120 度",
        "angle_convention": "unsigned angle between transformed face normals, degrees",
        "vertices": vertices,
        "faces": faces,
        "creases": creases,
        "connections": connections,
        "ground_truth": {
            "category": "angle_over_limit",
            "generator_seed": seed,
            "expected_valid": True,
            "true_fold_angles": {"E-A1": 120.0, "E-A2": 90.0},
            "expected_closure_failures": [],
            "expected_angle_violations": [
                {
                    "connection_id": "E-A1",
                    "actual_angle": 120.0,
                    "angle_range": [70.0, 100.0],
                    "deviation": 20.0,
                    "direction": "above_max",
                }
            ],
            "expected_texture_breaks": [],
            "note": "连接边本身是共享折线，闭合仍精确；问题只在角度约束。",
        },
    }


def _texture_break_sample(seed: int) -> dict[str, Any]:
    plan = _cube_plan(
        "PC-TEXTURE-004",
        "纹理断裂：顶盖 F5 网格相位错位 0.5 周期",
        "texture_break",
        seed,
    )
    cap_texture = plan["faces"][5]["texture"]
    cap_texture["phase"] = 0.5
    cap_texture["continuity_mode"] = "phase_mismatch_deliberate"
    cap_texture["note"] = "人工构造：顶盖纹理相对接缝相位偏移，导致折线处剖面不连续。"
    plan["ground_truth"].update(
        {
            "expected_valid": True,
            "true_fold_angles": {connection["id"]: 90.0 for connection in plan["connections"]},
            "expected_closure_failures": [],
            "expected_angle_violations": [],
            "expected_texture_breaks": [
                {
                    "connection_id": "E-S-FT",
                    "crease_id": None,
                    "affected_face_ids": ["F4", "F5"],
                    "suspect_face_id": "F5",
                    "edge_vertices": ["V1_0/V1_4", "V2_0/V2_4"],
                    "reason": "F5 纹理相位偏移 0.5 个周期，与 F4 在 E-S-FT 接缝处纹理剖面不连续。",
                }
            ],
            "note": "F5 的全部接缝都会被检测到剖面异常；验收至少定位 E-S-FT 与 F5。",
        }
    )
    return plan


def _closure_failure_sample(seed: int) -> dict[str, Any]:
    plan = _cube_plan(
        "PC-CLOSURE-005",
        "连接边闭合失败：E-S-RB 端点配对被交叉错配",
        "closure_failure",
        seed,
    )
    for connection in plan["connections"]:
        if connection["id"] == "E-S-RB":
            connection["endpoint_pairs"] = [["V3_2", "V2_2"], ["V2_2", "V2_3"]]
            connection["edge_a"] = ["V3_2", "V2_2"]
            connection["edge_b"] = ["V2_2", "V2_3"]
            connection["note"] = "人工构造：将右面/背面两条边界边的端点交叉配对，造成 1 mm 闭合冲突。"
    plan["ground_truth"].update(
        {
            "expected_valid": True,
            "true_fold_angles": {connection["id"]: 90.0 for connection in plan["connections"]},
            "expected_closure_failures": [
                {
                    "connection_id": "E-S-RB",
                    "raw_max_error_mm": 1.0,
                    "tolerance_mm": 0.0001,
                    "cause": "endpoint_pair_cross_mismatch",
                }
            ],
            "expected_angle_violations": [],
            "expected_texture_breaks": [],
            "note": "最小二乘面位置调整会给出折中位置，但刚性面与其余约束使残余误差仍高于容差。",
        }
    )
    return plan


def _schema_malformed_sample(seed: int) -> dict[str, Any]:
    plan = _cube_plan(
        "PC-SCHEMA-006",
        "结构描述错误：连接编号重复、角度上下限颠倒且区间退化",
        "schema_malformed",
        seed,
    )
    connections = plan["connections"]
    for connection in connections:
        if connection["id"] == "E-HR":
            connection["angle_range"] = [120.0, 80.0]
            connection["note"] = "人工构造：上下限颠倒"
        if connection["id"] == "E-HT":
            connection["angle_range"] = [90.0, 90.0]
            connection["note"] = "人工构造：非退化检查失败"
    duplicate = copy.deepcopy(next(item for item in connections if item["id"] == "E-HL"))
    duplicate["note"] = "人工构造：与已有 E-HL 编号重复"
    connections.append(duplicate)
    plan["ground_truth"].update(
        {
            "expected_valid": False,
            "expected_error_codes": [
                "CONNECTION_ID_DUPLICATE",
                "ANGLE_RANGE_REVERSED",
                "ANGLE_RANGE_DEGENERATE",
            ],
            "expected_error_element_ids": ["E-HL", "E-HR", "E-HT"],
            "note": "错误清单必须按连接边输出编号、代码与原因，并拒绝进入生成流程。",
        }
    )
    return plan


def build_samples(seed: int = DEFAULT_SEED) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    _ = rng.random()
    return [
        _normal_sample(seed),
        _ref_out_of_range_sample(seed),
        _angle_over_limit_sample(seed),
        _texture_break_sample(seed),
        _closure_failure_sample(seed),
        _schema_malformed_sample(seed),
    ]


def generate_samples(out_dir: str | Path = "samples", seed: int = DEFAULT_SEED) -> list[Path]:
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    samples = build_samples(seed)
    paths: list[Path] = []
    manifest = {
        "generator": "papercraft.local-fixed-seed-generator",
        "seed": seed,
        "sample_count": len(samples),
        "samples": [],
    }
    for sample in samples:
        path = out_path / f"{sample['plan_id']}.plan.json"
        dump_json(path, sample)
        paths.append(path)
        manifest["samples"].append(
            {
                "plan_id": sample["plan_id"],
                "file": path.name,
                "category": sample["ground_truth"]["category"],
                "expected_valid": sample["ground_truth"]["expected_valid"],
                "title": sample["title"],
            }
        )
    dump_json(out_path / "generator_manifest.json", manifest)
    return paths


def write_sample_bundle(out_dir: str | Path, seed: int = DEFAULT_SEED) -> list[Path]:
    return generate_samples(out_dir, seed)
