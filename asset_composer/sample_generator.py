"""Deterministic sample and truth generation with fixed default seed."""

from __future__ import annotations

import copy
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from .engine import Engine
from .errors import ProjectValidationError, ValidationIssue
from .graph import build_graph
from .parser import parse_project


DEFAULT_SEED = 20261129
GENERATOR_VERSION = 1


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n"


def _write_json(path: Path, value: Any) -> bytes:
    payload = _canonical_json(value).encode("utf-8")
    path.write_bytes(payload)
    return payload


def _valid_project(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)

    def jitter(base: float, amount: float) -> float:
        return round(base + rng.uniform(-amount, amount), 3)

    return {
        "schema_version": 1,
        "project_id": f"doc-assets-{seed}",
        "name": "纪录片后期资产合成样本",
        "attribute_bounds": {
            "quality": {"min": 0, "max": 100},
            "color": {"min": 0, "max": 1},
            "stability": {"min": 0, "max": 1},
            "compatibility": {"min": 0, "max": 100},
            "loudness": {"min": -60, "max": 0},
            "duration": {"min": 0, "max": 600},
        },
        "materials": [
            {
                "id": "M001",
                "type": "video",
                "duration": jitter(14, 1),
                "scene": "S01",
                "attributes": {
                    "quality": jitter(78, 1),
                    "color": jitter(0.8, 0.01),
                    "stability": jitter(0.9, 0.01),
                    "compatibility": 55,
                },
                "available": 3,
            },
            {
                "id": "M002",
                "type": "video",
                "duration": 18,
                "scene": "S02",
                "attributes": {
                    "quality": jitter(72, 1),
                    "color": jitter(0.74, 0.01),
                    "stability": jitter(0.86, 0.01),
                    "compatibility": 48,
                },
                "available": 2,
            },
            {
                "id": "M003",
                "type": "video",
                "duration": 12,
                "scene": "S03",
                "attributes": {
                    "quality": jitter(61, 1),
                    "color": jitter(0.66, 0.01),
                    "stability": jitter(0.78, 0.01),
                    "compatibility": 42,
                },
                "available": 2,
            },
            {
                "id": "M004",
                "type": "audio",
                "duration": 16,
                "scene": "S01",
                "attributes": {
                    "quality": jitter(74, 1),
                    "stability": jitter(0.94, 0.01),
                    "loudness": -17,
                    "compatibility": 60,
                },
                "available": 3,
            },
            {
                "id": "M005",
                "type": "audio",
                "duration": 21,
                "scene": "S02",
                "attributes": {
                    "quality": jitter(68, 1),
                    "stability": jitter(0.9, 0.01),
                    "loudness": -21,
                    "compatibility": 52,
                },
                "available": 2,
            },
            {
                "id": "M006",
                "type": "image",
                "duration": 1,
                "scene": "S02",
                "attributes": {
                    "quality": jitter(83, 1),
                    "color": jitter(0.9, 0.01),
                    "stability": jitter(0.95, 0.01),
                    "compatibility": 66,
                },
                "available": 3,
            },
            {
                "id": "M007",
                "type": "video",
                "duration": 25,
                "scene": "S04",
                "attributes": {
                    "quality": jitter(88, 1),
                    "color": jitter(0.84, 0.01),
                    "stability": jitter(0.84, 0.01),
                    "compatibility": 62,
                },
                "available": 2,
            },
            {
                "id": "M008",
                "type": "audio",
                "duration": 25,
                "scene": "S04",
                "attributes": {
                    "quality": jitter(79, 1),
                    "stability": jitter(0.92, 0.01),
                    "loudness": -15,
                    "compatibility": 58,
                },
                "available": 3,
            },
            {
                "id": "M009",
                "type": "image",
                "duration": 1,
                "scene": "S01",
                "attributes": {
                    "quality": jitter(48, 1),
                    "color": jitter(0.58, 0.01),
                    "stability": jitter(0.66, 0.01),
                    "compatibility": 35,
                },
                "available": 2,
            },
            {
                "id": "M010",
                "type": "video",
                "duration": 9,
                "scene": "S05",
                "attributes": {
                    "quality": jitter(57, 1),
                    "color": jitter(0.62, 0.01),
                    "stability": jitter(0.74, 0.01),
                    "compatibility": 40,
                },
                "available": 2,
            },
        ],
        "recipes": [
            {
                "id": "R01",
                "name": "基础调色混音",
                "required_materials": [
                    {
                        "key": "main_video",
                        "types": ["video"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 55}},
                    },
                    {
                        "key": "sound_bed",
                        "types": ["audio"],
                        "quantity": 1,
                        "constraints": {"stability": {"min": 0.85}},
                    },
                ],
                "prerequisites": [],
                "aggregation": {"quality": "mean", "color": "mean"},
                "steps": [
                    {
                        "id": "normalize",
                        "name": "标准化",
                        "process": "normalize",
                        "params": {"target_loudness": -18, "headroom_db": 3},
                        "input_constraints": {"stability": {"min": 0.6}},
                        "effects": {"compatibility": {"add": 4}},
                    },
                    {
                        "id": "grade",
                        "name": "调色",
                        "process": "color_grade",
                        "params": {"contrast": 1.08, "saturation": 1.05},
                        "input_constraints": {"quality": {"min": 50}},
                        "effects": {
                            "quality": {"add": 2},
                            "color": {"add": 0.04},
                        },
                    },
                ],
                "output": {
                    "asset_type": "clip",
                    "quantity": 1,
                    "attribute_effects": {
                        "quality": {"add": 3},
                        "compatibility": {"add": 12},
                        "stability": {"add": 0.01},
                    },
                },
            },
            {
                "id": "R02",
                "name": "纪录成片总控",
                "required_materials": [
                    {
                        "key": "hero_video",
                        "types": ["video"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 65}},
                    },
                    {
                        "key": "hero_audio",
                        "types": ["audio"],
                        "quantity": 1,
                        "constraints": {"stability": {"min": 0.8}},
                    },
                ],
                "prerequisites": ["R01"],
                "aggregation": {"quality": "mean", "color": "mean"},
                "steps": [
                    {
                        "id": "edit",
                        "name": "节奏剪辑",
                        "process": "timeline_edit",
                        "params": {"cadence": "slow", "handle_frames": 12},
                        "input_constraints": {"quality": {"min": 55}},
                        "effects": {
                            "quality": {"add": 2},
                            "compatibility": {"add": 3},
                        },
                    },
                    {
                        "id": "mix",
                        "name": "终混",
                        "process": "audio_mix",
                        "params": {"target_loudness": -16, "dialogue_priority": True},
                        "input_constraints": {"stability": {"min": 0.7}},
                        "effects": {
                            "compatibility": {"add": 5},
                            "stability": {"add": 0.01},
                        },
                    },
                ],
                "output": {
                    "asset_type": "clip",
                    "quantity": 1,
                    "attribute_effects": {
                        "quality": {"add": 5},
                        "compatibility": {"add": 5},
                    },
                },
            },
            {
                "id": "R03",
                "name": "竖屏短片重构",
                "required_materials": [
                    {
                        "key": "motion",
                        "types": ["video"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 50}},
                    },
                    {
                        "key": "still",
                        "types": ["image"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 40}},
                    },
                ],
                "prerequisites": [],
                "steps": [
                    {
                        "id": "reframe",
                        "name": "智能重构",
                        "process": "reframe",
                        "params": {"aspect": "9:16", "tracking": "subject"},
                        "input_constraints": {"stability": {"min": 0.6}},
                        "effects": {
                            "quality": {"add": -2},
                            "compatibility": {"add": 8},
                        },
                    }
                ],
                "output": {
                    "asset_type": "short_clip",
                    "quantity": 1,
                    "attribute_effects": {
                        "quality": {"add": 1},
                        "compatibility": {"add": 20},
                        "stability": {"add": 0.01},
                    },
                },
            },
            {
                "id": "R04",
                "name": "档案修复",
                "required_materials": [
                    {
                        "key": "archive_video",
                        "types": ["video"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 45}},
                    },
                    {
                        "key": "archive_audio",
                        "types": ["audio"],
                        "quantity": 1,
                        "constraints": {"stability": {"min": 0.75}},
                    },
                ],
                "prerequisites": [],
                "steps": [
                    {
                        "id": "denoise",
                        "name": "降噪",
                        "process": "denoise",
                        "params": {"strength": 0.6},
                        "input_constraints": {"stability": {"min": 0.5}},
                        "effects": {
                            "quality": {"add": 4},
                            "color": {"add": 0.02},
                        },
                    },
                    {
                        "id": "stabilize",
                        "name": "稳定",
                        "process": "stabilize",
                        "params": {"crop_ratio": 0.03},
                        "input_constraints": {"quality": {"min": 45}},
                        "effects": {
                            "stability": {"add": 0.02},
                            "compatibility": {"add": 3},
                        },
                    },
                ],
                "output": {
                    "asset_type": "clip",
                    "quantity": 1,
                    "attribute_effects": {
                        "quality": {"add": 1},
                        "compatibility": {"add": 8},
                        "stability": {"add": 0.01},
                    },
                },
            },
            {
                "id": "R05",
                "name": "未排期的专题包",
                "required_materials": [
                    {
                        "key": "cover",
                        "types": ["image"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 70}},
                    },
                    {
                        "key": "narration",
                        "types": ["audio"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 60}},
                    },
                ],
                "prerequisites": [],
                "steps": [
                    {
                        "id": "package",
                        "name": "专题封装",
                        "process": "package",
                        "params": {"chapters": 3},
                        "input_constraints": {},
                        "effects": {"compatibility": {"add": 10}},
                    }
                ],
                "output": {
                    "asset_type": "featurette",
                    "quantity": 1,
                    "attribute_effects": {},
                },
            },
            {
                "id": "R06",
                "name": "播客母带",
                "required_materials": [
                    {
                        "key": "voice",
                        "types": ["audio"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 60}},
                    }
                ],
                "prerequisites": [],
                "steps": [
                    {
                        "id": "loudness",
                        "name": "响度标准化",
                        "process": "loudness_norm",
                        "params": {"target_lufs": -16},
                        "input_constraints": {"stability": {"min": 0.8}},
                        "effects": {
                            "loudness": {"set": -16},
                            "quality": {"add": 2},
                            "stability": {"add": 0.01},
                        },
                    }
                ],
                "output": {
                    "asset_type": "audio_master",
                    "quantity": 1,
                    "attribute_effects": {"quality": {"add": 3}},
                },
            },
            {
                "id": "R07",
                "name": "航拍全景",
                "required_materials": [
                    {
                        "key": "aerial",
                        "types": ["drone"],
                        "quantity": 1,
                        "constraints": {"quality": {"min": 65}},
                    }
                ],
                "prerequisites": [],
                "steps": [
                    {
                        "id": "aerial_stabilize",
                        "name": "航拍稳定",
                        "process": "aerial_stabilize",
                        "params": {"horizon_lock": True},
                        "input_constraints": {},
                        "effects": {"stability": {"add": 0.05}},
                    }
                ],
                "output": {
                    "asset_type": "drone_clip",
                    "quantity": 1,
                    "attribute_effects": {},
                },
            },
        ],
        "demands": [
            {
                "id": "D01",
                "name": "主纪录片成片",
                "quantity": 1,
                "requirements": {
                    "asset_type": "clip",
                    "attributes": {
                        "quality": {"min": 80},
                        "color": {"min": 0.8},
                        "stability": {"min": 0.88},
                        "compatibility": {"min": 65},
                    },
                    "required_processes": ["color_grade"],
                },
            },
            {
                "id": "D02",
                "name": "竖屏社媒双条",
                "quantity": 2,
                "requirements": {
                    "asset_type": "short_clip",
                    "attributes": {
                        "quality": {"min": 80},
                        "color": {"min": 0.75},
                        "stability": {"min": 0.85},
                        "compatibility": {"min": 85},
                    },
                    "required_processes": ["reframe"],
                },
            },
            {
                "id": "D03",
                "name": "播客母带",
                "quantity": 1,
                "requirements": {
                    "asset_type": "audio_master",
                    "attributes": {
                        "quality": {"min": 70},
                        "loudness": {"min": -18},
                        "stability": {"min": 0.85},
                    },
                    "required_processes": ["loudness_norm"],
                },
            },
            {
                "id": "D04",
                "name": "航拍开场（缺素材）",
                "quantity": 1,
                "requirements": {
                    "asset_type": "drone_clip",
                    "attributes": {"quality": {"min": 70}},
                    "required_processes": ["aerial_stabilize"],
                },
            },
            {
                "id": "D05",
                "name": "需要额外超分步骤",
                "quantity": 1,
                "requirements": {
                    "asset_type": "clip",
                    "attributes": {"quality": {"min": 50}},
                    "required_processes": ["neural_upscale"],
                },
            },
            {
                "id": "D06",
                "name": "超高标准属性",
                "quantity": 1,
                "requirements": {
                    "asset_type": "clip",
                    "attributes": {
                        "quality": {"min": 99},
                        "compatibility": {"min": 99},
                    },
                    "required_processes": [],
                },
            },
        ],
    }


def _minimal_invalid_base() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "project_id": "invalid-fixture",
        "name": "非法样本基础",
        "attribute_bounds": {
            "quality": {"min": 0, "max": 100},
        },
        "materials": [
            {
                "id": "M1",
                "type": "video",
                "duration": 10,
                "scene": "S1",
                "attributes": {"quality": 70},
                "available": 1,
            }
        ],
        "recipes": [
            {
                "id": "R1",
                "name": "基础配方",
                "required_materials": [
                    {
                        "key": "main",
                        "types": ["video"],
                        "quantity": 1,
                        "constraints": {},
                    }
                ],
                "prerequisites": [],
                "steps": [
                    {
                        "id": "s1",
                        "name": "处理",
                        "process": "demo_process",
                        "params": {},
                        "input_constraints": {},
                        "effects": {},
                    }
                ],
                "output": {
                    "asset_type": "clip",
                    "quantity": 1,
                    "attribute_effects": {},
                },
            }
        ],
        "demands": [
            {
                "id": "D1",
                "name": "基础需求",
                "quantity": 1,
                "requirements": {
                    "asset_type": "clip",
                    "attributes": {},
                    "required_processes": [],
                },
            }
        ],
    }


def _invalid_fixtures() -> dict[str, tuple[dict[str, Any], str]]:
    fixtures: dict[str, tuple[dict[str, Any], str]] = {}

    empty = _minimal_invalid_base()
    empty["recipes"][0]["required_materials"] = []
    fixtures["invalid_empty_materials.json"] = (
        empty,
        "empty_required_materials",
    )

    duplicate = _minimal_invalid_base()
    duplicate["materials"].append(copy.deepcopy(duplicate["materials"][0]))
    fixtures["invalid_duplicate_material.json"] = (
        duplicate,
        "duplicate_material_id",
    )

    out_of_range = _minimal_invalid_base()
    out_of_range["materials"][0]["attributes"]["quality"] = 120
    fixtures["invalid_attribute_range.json"] = (
        out_of_range,
        "attribute_out_of_range",
    )

    zero_quantity = _minimal_invalid_base()
    zero_quantity["demands"][0]["quantity"] = 0
    fixtures["invalid_zero_demand.json"] = (
        zero_quantity,
        "invalid_demand_quantity",
    )

    cyclic = _minimal_invalid_base()
    cyclic["recipes"][0]["prerequisites"] = ["R2"]
    second = copy.deepcopy(cyclic["recipes"][0])
    second["id"] = "R2"
    second["name"] = "循环配方"
    second["prerequisites"] = ["R1"]
    cyclic["recipes"].append(second)
    fixtures["invalid_cycle.json"] = (cyclic, "cyclic_prerequisite")
    return fixtures


def _parse_truth(project_data: dict[str, Any]) -> dict[str, Any]:
    project = parse_project(project_data)
    graph = build_graph(project)
    result = Engine(project).analyze()
    return {
        "counts": {
            "materials": len(project.materials),
            "recipes": len(project.recipes),
            "demands": len(project.demands),
            "graph_nodes": len(graph["nodes"]),
            "graph_edges": len(graph["edges"]),
        },
        "material_ids": sorted(material.id for material in project.materials),
        "recipe_ids": sorted(recipe.id for recipe in project.recipes),
        "demand_ids": sorted(demand.id for demand in project.demands),
        "graph_counts": {
            "nodes": graph["node_counts"],
            "edges": graph["edge_counts"],
        },
        "canonical_run": {
            "summary": result.summary,
            "demand_results": [
                {
                    "demand_id": item["demand"]["id"],
                    "feasible": item["feasible"],
                    "combination_count": item["combination_count"],
                    "combination_ids": [
                        combo["combination_id"] for combo in item["combinations"]
                    ],
                    "missing_kinds": [
                        attribution["kind"]
                        for attribution in (
                            item["missing_attribution"]["items"]
                            if item["missing_attribution"]
                            else []
                        )
                    ],
                }
                for item in result.demand_results
            ],
            "discovery_first_order": [
                item["recipe_id"] for item in result.discovery["first_discoveries"]
            ],
            "unreachable_recipe_ids": [
                item["recipe_id"]
                for item in result.discovery["unreachable_recipes"]
            ],
        },
    }


def _event_examples() -> dict[str, Any]:
    return {
        "events": [
            {
                "label": "替换 M001 为低质量源",
                "event": {
                    "type": "replace_material",
                    "material_id": "M001",
                    "replacement": {
                        "id": "M001",
                        "type": "video",
                        "duration": 14,
                        "scene": "S01",
                        "attributes": {
                            "quality": 52,
                            "color": 0.62,
                            "stability": 0.8,
                            "compatibility": 45,
                        },
                        "available": 3,
                    },
                },
            },
            {
                "label": "提高 R01 调色质量增益",
                "event": {
                    "type": "update_recipe",
                    "recipe_id": "R01",
                    "step_id": "grade",
                    "params": {
                        "contrast": 1.18,
                        "saturation": 1.12,
                    },
                    "effects": {
                        "quality": {"add": 9},
                        "color": {"add": 0.08},
                    },
                },
            },
        ]
    }


def generate_sample(
    output_dir: str | Path = "artifacts/generated",
    *,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    project_data = _valid_project(seed)
    project_bytes = _write_json(out / "sample_project.json", project_data)
    _write_json(out / "event_examples.json", _event_examples())

    parse_truth = _parse_truth(project_data)
    truth: dict[str, Any] = {
        "generator": {
            "version": GENERATOR_VERSION,
            "seed": seed,
            "deterministic": True,
        },
        "project_file": "sample_project.json",
        "project_sha256": hashlib.sha256(project_bytes).hexdigest(),
        "parse_truth": parse_truth,
        "invalid_cases": [],
    }

    for filename, (fixture, expected_code) in _invalid_fixtures().items():
        _write_json(out / filename, fixture)
        issues: list[ValidationIssue] = []
        try:
            parse_project(fixture)
        except ProjectValidationError as exc:
            issues = list(exc.issues)
        codes = {issue.code for issue in issues}
        if expected_code not in codes:
            raise RuntimeError(
                f"generated fixture {filename} did not produce {expected_code}: {codes}"
            )
        primary = next(issue for issue in issues if issue.code == expected_code)
        truth["invalid_cases"].append(
            {
                "file": filename,
                "expected_code": expected_code,
                "path": primary.path,
                "message": primary.message,
                "all_issues": [issue.to_dict() for issue in issues],
            }
        )

    _write_json(out / "sample_truth.json", truth)
    return truth
