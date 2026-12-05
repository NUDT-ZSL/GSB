"""Deterministic fixed-seed sample scenario and injected acceptance truth."""

from __future__ import annotations

import copy
import random
from pathlib import Path
from typing import Any

from .jsonio import dump_json

DEFAULT_SEED = 20261206


def _interface(interface_id: str, interface_type: str, role: str) -> dict[str, str]:
    return {"id": interface_id, "interface_type": interface_type, "role": role}


def _component(
    cid: str,
    name: str,
    level: int,
    self_weight: float,
    load_capacity: float,
    interface_type: str,
    interfaces: list[dict[str, str]],
    allocation_weight: float = 1.0,
    weak_interface_id: str | None = None,
) -> dict[str, Any]:
    component: dict[str, Any] = {
        "id": cid,
        "name": name,
        "level": level,
        "self_weight": self_weight,
        "load_capacity": load_capacity,
        "interface_type": interface_type,
        "allocation_weight": allocation_weight,
        "interfaces": interfaces,
    }
    if weak_interface_id is not None:
        component["weak_interface_id"] = weak_interface_id
    return component


def build_sample_documents(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Build the four input documents plus adjusted variants and truth."""
    rng = random.Random(seed)
    batch_code = rng.randint(1000, 9999)

    components: list[dict[str, Any]] = [
        _component(
            "C-L1-A",
            f"回收松木底梁 A（批次 {batch_code}）",
            1,
            26.0,
            180.0,
            "TENON-A",
            [
                _interface("C-L1-A/BOTTOM", "TENON-A", "bottom"),
                _interface("C-L1-A/TOP", "TENON-A", "top"),
            ],
        ),
        _component(
            "C-L1-B",
            f"回收松木底梁 B（批次 {batch_code + 1}）",
            1,
            24.0,
            170.0,
            "TENON-A",
            [
                _interface("C-L1-B/BOTTOM-1", "TENON-A", "bottom"),
                _interface("C-L1-B/BOTTOM-2", "TENON-A", "bottom"),
                _interface("C-L1-B/TOP", "TENON-A", "top"),
            ],
        ),
        _component(
            "C-L1-C",
            f"旧杉木独立支撑 C（批次 {batch_code + 2}）",
            1,
            18.0,
            160.0,
            "TENON-B",
            [
                _interface("C-L1-C/BOTTOM", "TENON-B", "bottom"),
                _interface("C-L1-C/TOP", "TENON-B", "top"),
            ],
        ),
        _component(
            "C-L2-MAIN",
            "二层双路径主架",
            2,
            18.0,
            140.0,
            "TENON-A",
            [
                _interface("C-L2-MAIN/BOTTOM-A", "TENON-A", "bottom"),
                _interface("C-L2-MAIN/BOTTOM-B", "TENON-A", "bottom"),
                _interface("C-L2-MAIN/TOP", "TENON-A", "top"),
            ],
        ),
        _component(
            "C-X-BAD",
            "接口不匹配的回收构件 X",
            2,
            10.0,
            80.0,
            "TENON-C",
            [
                _interface("C-X-BAD/BOTTOM", "TENON-C", "bottom"),
                _interface("C-X-BAD/TOP", "TENON-C", "top"),
            ],
        ),
        _component(
            "C-L2-EXT",
            "二层扩展架（计划接独立支撑 C）",
            2,
            12.0,
            120.0,
            "TENON-B",
            [
                _interface("C-L2-EXT/BOTTOM", "TENON-B", "bottom"),
                _interface("C-L2-EXT/TOP", "TENON-B", "top"),
            ],
        ),
        _component(
            "C-L3-WEAK",
            "第三层展示架（注入薄弱接口）",
            3,
            58.0,
            90.0,
            "TENON-A",
            [
                _interface("C-L3-WEAK/BOTTOM", "TENON-A", "bottom"),
                _interface("C-L3-WEAK/TOP", "TENON-A", "top"),
            ],
            weak_interface_id="C-L3-WEAK/BOTTOM",
        ),
        _component(
            "C-L4-DISPLAY",
            "第四层轻量展陈台",
            4,
            46.0,
            160.0,
            "TENON-A",
            [
                _interface("C-L4-DISPLAY/BOTTOM", "TENON-A", "bottom"),
                _interface("C-L4-DISPLAY/TOP", "TENON-A", "top"),
            ],
        ),
    ]

    decoy_types = ["TENON-A", "TENON-B", "DOVETAIL-C"]
    for index in range(3):
        cid = f"C-DECOY-{index + 1:02d}"
        interface_type = rng.choice(decoy_types)
        weight = round(rng.uniform(8.0, 20.0), 3)
        capacity = round(rng.uniform(80.0, 220.0), 3)
        level = rng.randint(1, 3)
        components.append(
            _component(
                cid,
                f"未参与本序列的回收备料 {index + 1}",
                level,
                weight,
                capacity,
                interface_type,
                [
                    _interface(f"{cid}/BOTTOM", interface_type, "bottom"),
                    _interface(f"{cid}/TOP", interface_type, "top"),
                ],
            )
        )

    component_doc = {
        "schema_version": "1.0",
        "seed": seed,
        "generator": "fixed_seed_exhibit_stand_sample",
        "components": components,
    }

    support_doc = {
        "schema_version": "1.0",
        "seed": seed,
        "base_supports": [
            {"id": "BASE-A", "interface_id": "BASE-A/IF", "interface_type": "TENON-A", "label": "底座支撑点 A", "allocation_weight": 1.0},
            {"id": "BASE-B", "interface_id": "BASE-B/IF", "interface_type": "TENON-A", "label": "底座支撑点 B", "allocation_weight": 1.0},
            {"id": "BASE-C", "interface_id": "BASE-C/IF", "interface_type": "TENON-A", "label": "底座支撑点 C", "allocation_weight": 1.0},
            {"id": "BASE-D", "interface_id": "BASE-D/IF", "interface_type": "TENON-B", "label": "底座支撑点 D", "allocation_weight": 1.0},
        ],
    }

    assembly_doc = {
        "schema_version": "1.0",
        "seed": seed,
        "active_component_ids": ["C-L1-A", "C-L1-B", "C-L1-C"],
        "connections": [],
        "support_contacts": [
            {
                "id": "SC-L1A-BASEA",
                "support_id": "BASE-A",
                "base_interface_id": "BASE-A/IF",
                "component_id": "C-L1-A",
                "component_interface_id": "C-L1-A/BOTTOM",
                "interface_type": "TENON-A",
                "allocation_weight": 1.0,
            },
            {
                "id": "SC-L1B-BASEB",
                "support_id": "BASE-B",
                "base_interface_id": "BASE-B/IF",
                "component_id": "C-L1-B",
                "component_interface_id": "C-L1-B/BOTTOM-1",
                "interface_type": "TENON-A",
                "allocation_weight": 1.0,
            },
            {
                "id": "SC-L1B-BASEC",
                "support_id": "BASE-C",
                "base_interface_id": "BASE-C/IF",
                "component_id": "C-L1-B",
                "component_interface_id": "C-L1-B/BOTTOM-2",
                "interface_type": "TENON-A",
                "allocation_weight": 1.0,
            },
            {
                "id": "SC-L1C-BASED",
                "support_id": "BASE-D",
                "base_interface_id": "BASE-D/IF",
                "component_id": "C-L1-C",
                "component_interface_id": "C-L1-C/BOTTOM",
                "interface_type": "TENON-B",
                "allocation_weight": 1.0,
            },
        ],
    }

    command_doc = {
        "schema_version": "1.0",
        "seed": seed,
        "turns": [
            {
                "turn": 1,
                "instructions": [
                    {
                        "seq": 1,
                        "op": "add",
                        "component_id": "C-X-BAD",
                        "attachment": {
                            "edge_id": "CN-BAD-TO-L1A",
                            "attachment_type": "connection",
                            "lower_component_id": "C-L1-A",
                            "lower_interface_id": "C-L1-A/TOP",
                            "component_interface_id": "C-X-BAD/BOTTOM",
                            "interface_type": "TENON-A",
                        },
                    },
                    {
                        "seq": 2,
                        "op": "add",
                        "component_id": "C-L2-MAIN",
                        "attachments": [
                            {
                                "edge_id": "CN-L2MAIN-L1A",
                                "attachment_type": "connection",
                                "lower_component_id": "C-L1-A",
                                "lower_interface_id": "C-L1-A/TOP",
                                "component_interface_id": "C-L2-MAIN/BOTTOM-A",
                                "interface_type": "TENON-A",
                            },
                            {
                                "edge_id": "CN-L2MAIN-L1B",
                                "attachment_type": "connection",
                                "lower_component_id": "C-L1-B",
                                "lower_interface_id": "C-L1-B/TOP",
                                "component_interface_id": "C-L2-MAIN/BOTTOM-B",
                                "interface_type": "TENON-A",
                            },
                        ],
                    },
                    {"seq": 3, "op": "remove", "component_id": "C-L1-A"},
                ],
            },
            {
                "turn": 2,
                "instructions": [
                    {"seq": 1, "op": "cut_edge", "edge_id": "SC-L1C-BASED"},
                    {
                        "seq": 2,
                        "op": "add",
                        "component_id": "C-L2-EXT",
                        "attachment": {
                            "edge_id": "CN-L2EXT-L1C",
                            "attachment_type": "connection",
                            "lower_component_id": "C-L1-C",
                            "lower_interface_id": "C-L1-C/TOP",
                            "component_interface_id": "C-L2-EXT/BOTTOM",
                            "interface_type": "TENON-B",
                        },
                    },
                ],
            },
            {
                "turn": 3,
                "instructions": [
                    {
                        "seq": 1,
                        "op": "add",
                        "component_id": "C-L3-WEAK",
                        "attachment": {
                            "edge_id": "CN-L3WEAK-L2MAIN",
                            "attachment_type": "connection",
                            "lower_component_id": "C-L2-MAIN",
                            "lower_interface_id": "C-L2-MAIN/TOP",
                            "component_interface_id": "C-L3-WEAK/BOTTOM",
                            "interface_type": "TENON-A",
                        },
                    },
                    {
                        "seq": 2,
                        "op": "add",
                        "component_id": "C-L4-DISPLAY",
                        "attachment": {
                            "edge_id": "CN-L4-L3WEAK",
                            "attachment_type": "connection",
                            "lower_component_id": "C-L3-WEAK",
                            "lower_interface_id": "C-L3-WEAK/TOP",
                            "component_interface_id": "C-L4-DISPLAY/BOTTOM",
                            "interface_type": "TENON-A",
                        },
                    },
                    {"seq": 3, "op": "remove", "component_id": "C-L2-MAIN"},
                ],
            },
            {
                "turn": 4,
                "instructions": [
                    {"seq": 1, "op": "remove", "component_id": "C-L2-MAIN"},
                    {"seq": 2, "op": "remove", "component_id": "C-L1-A"},
                ],
            },
        ],
    }

    capacity_adjusted = copy.deepcopy(component_doc)
    for component in capacity_adjusted["components"]:
        if component["id"] == "C-L3-WEAK":
            component["load_capacity"] = 260.0
    capacity_adjusted["adjustment_note"] = "将注入薄弱第三层构件承载上限由 90 提高到 260"

    weight_adjusted = copy.deepcopy(component_doc)
    for component in weight_adjusted["components"]:
        if component["id"] == "C-L1-A":
            component["allocation_weight"] = 3.0
    weight_adjusted["adjustment_note"] = "将 C-L1-A 的支撑分摊权重由 1 提高到 3，双路径载荷按 3:1 重分摊"

    ground_truth = {
        "seed": seed,
        "generator": "stand_planner.sample.build_sample_documents",
        "injected_weak_interface_truth": [
            {
                "turn_index": 3,
                "component_id": "C-L3-WEAK",
                "interface_id": "C-L3-WEAK/BOTTOM",
                "critical_edge_id": "CN-L3WEAK-L2MAIN",
                "baseline_load_capacity": 90.0,
                "expected_actual_force_approx": 104.0,
                "expected_min_ratio": 1.1,
            }
        ],
        "expected_rejections": [
            {"turn_index": 1, "seq": 1, "reason_code": "E_INTERFACE", "component_id": "C-X-BAD"},
            {"turn_index": 1, "seq": 3, "reason_code": "E_HAS_DEPENDENT", "component_id": "C-L1-A"},
            {"turn_index": 2, "seq": 2, "reason_code": "E_UNSUPPORTED", "component_id": "C-L2-EXT"},
            {"turn_index": 3, "seq": 3, "reason_code": "E_HAS_DEPENDENT", "component_id": "C-L2-MAIN"},
        ],
        "expected_overload_lists": [
            {"turn_index": 1, "component_ids": []},
            {"turn_index": 2, "component_ids": []},
            {"turn_index": 3, "component_ids": ["C-L3-WEAK"]},
            {"turn_index": 4, "component_ids": []},
        ],
        "expected_collapses": [
            {
                "turn_index": 2,
                "trigger_component_id": "C-L1-C",
                "cause_type": "SUPPORT_PATH_CUT",
                "cut_edge_id": "SC-L1C-BASED",
                "sequence": ["C-L1-C"],
                "propagation_edge_ids": ["SC-L1C-BASED"],
            },
            {
                "turn_index": 3,
                "trigger_component_id": "C-L3-WEAK",
                "cause_type": "INTERFACE_OVERLOAD",
                "critical_edge_id": "CN-L3WEAK-L2MAIN",
                "sequence": ["C-L3-WEAK", "C-L4-DISPLAY"],
                "propagation_edge_ids": ["CN-L3WEAK-L2MAIN", "CN-L4-L3WEAK"],
            },
        ],
        "expected_turn4_baseline_judgments": [
            {"seq": 1, "accepted": True, "reason_code": None, "component_id": "C-L2-MAIN"},
            {"seq": 2, "accepted": True, "reason_code": None, "component_id": "C-L1-A"},
        ],
        "capacity_adjustment_expected": {
            "component_id": "C-L3-WEAK",
            "field": "load_capacity",
            "baseline_value": 90.0,
            "adjusted_value": 260.0,
            "unchanged_turn_indexes": [1, 2],
            "changed_turn_indexes": [3, 4],
            "adjusted_turn3_overload_ids": [],
            "adjusted_turn3_collapse_sequence": [],
            "adjusted_turn4_judgments": [
                {"seq": 1, "accepted": False, "reason_code": "E_HAS_DEPENDENT", "component_id": "C-L2-MAIN"},
                {"seq": 2, "accepted": False, "reason_code": "E_HAS_DEPENDENT", "component_id": "C-L1-A"},
            ],
        },
        "weight_adjustment_expected": {
            "component_id": "C-L1-A",
            "field": "allocation_weight",
            "baseline_value": 1.0,
            "adjusted_value": 3.0,
            "changed_turn_indexes": [1, 2, 3],
            "unchanged_turn_indexes": [4],
            "same_collapse_sequences": True,
        },
    }

    return {
        "components": component_doc,
        "base_supports": support_doc,
        "initial_assembly": assembly_doc,
        "commands": command_doc,
        "components_capacity_adjusted": capacity_adjusted,
        "components_weight_adjusted": weight_adjusted,
        "ground_truth": ground_truth,
    }


def generate_sample(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    """Generate all sample files and return their paths."""
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    documents = build_sample_documents(seed)
    paths = {
        "components": output_dir / "components.json",
        "base_supports": output_dir / "base_supports.json",
        "initial_assembly": output_dir / "initial_assembly.json",
        "commands": output_dir / "commands.json",
        "components_capacity_adjusted": output_dir / "components_capacity_adjusted.json",
        "components_weight_adjusted": output_dir / "components_weight_adjusted.json",
        "ground_truth": output_dir / "ground_truth.json",
    }
    for key, path in paths.items():
        dump_json(path, documents[key])
    return paths
