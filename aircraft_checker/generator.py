"""Deterministic benchmark fixture generator."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple


PART_NAMES = {
    "FUS-ROOT": "机身基准舱段",
    "FUS-FWD": "前舱段",
    "FUS-MID": "中舱段",
    "FUS-AFT": "后舱段",
    "FRAME-FWD": "前舱承力框",
    "COVER-FWD": "前舱检修口盖板",
    "SENSOR-FWD": "前舱口盖内侧传感器",
    "PLACARD-FWD": "前舱口盖内侧标牌座",
    "BRACKET-FWD": "前舱支撑支架",
    "FRAME-MID": "中舱承力框",
    "COVER-MID": "中舱检修口盖板",
    "SENSOR-MID": "中舱口盖内侧传感器",
    "RACK-MID": "中舱设备架",
    "FRAME-AFT": "后舱承力框",
    "COVER-AFT": "后舱检修口盖板",
    "SENSOR-AFT": "后舱口盖内侧传感器",
    "RACK-AFT": "后舱设备架",
}

PART_PARENTS = {
    "FUS-ROOT": None,
    "FUS-FWD": "FUS-ROOT",
    "FUS-MID": "FUS-ROOT",
    "FUS-AFT": "FUS-ROOT",
    "FRAME-FWD": "FUS-FWD",
    "COVER-FWD": "FRAME-FWD",
    "SENSOR-FWD": "COVER-FWD",
    "PLACARD-FWD": "COVER-FWD",
    "BRACKET-FWD": "FUS-FWD",
    "FRAME-MID": "FUS-MID",
    "COVER-MID": "FRAME-MID",
    "SENSOR-MID": "COVER-MID",
    "RACK-MID": "FUS-MID",
    "FRAME-AFT": "FUS-AFT",
    "COVER-AFT": "FRAME-AFT",
    "SENSOR-AFT": "COVER-AFT",
    "RACK-AFT": "FUS-AFT",
}

PART_POSITIONS = {
    "FUS-ROOT": [0.0, 0.0, 0.0],
    "FUS-FWD": [2.4, 0.0, 0.0],
    "FUS-MID": [0.0, 0.0, 0.0],
    "FUS-AFT": [-2.4, 0.0, 0.0],
    "FRAME-FWD": [2.4, 0.0, 0.8],
    "COVER-FWD": [2.4, 0.0, 1.5],
    "SENSOR-FWD": [2.4, 0.0, 1.6],
    "PLACARD-FWD": [2.4, 0.4, 1.55],
    "BRACKET-FWD": [1.9, 0.5, -0.3],
    "FRAME-MID": [0.0, 0.0, 0.8],
    "COVER-MID": [0.0, 0.0, 1.5],
    "SENSOR-MID": [0.0, 0.0, 1.6],
    "RACK-MID": [0.0, 0.6, -0.2],
    "FRAME-AFT": [-2.4, 0.0, 0.8],
    "COVER-AFT": [-2.4, 0.0, 1.5],
    "SENSOR-AFT": [-2.4, 0.0, 1.6],
    "RACK-AFT": [-2.4, -0.6, -0.2],
}

PART_SIZES = {
    "FUS-ROOT": [3.0, 2.4, 2.0],
    "FUS-FWD": [2.2, 2.2, 1.8],
    "FUS-MID": [2.2, 2.2, 1.8],
    "FUS-AFT": [2.2, 2.2, 1.8],
    "FRAME-FWD": [1.7, 1.4, 1.0],
    "COVER-FWD": [1.2, 0.8, 0.12],
    "SENSOR-FWD": [0.2, 0.2, 0.1],
    "PLACARD-FWD": [0.3, 0.15, 0.05],
    "BRACKET-FWD": [0.4, 0.3, 0.25],
    "FRAME-MID": [1.7, 1.4, 1.0],
    "COVER-MID": [1.2, 0.8, 0.12],
    "SENSOR-MID": [0.2, 0.2, 0.1],
    "RACK-MID": [0.8, 0.5, 0.5],
    "FRAME-AFT": [1.7, 1.4, 1.0],
    "COVER-AFT": [1.2, 0.8, 0.12],
    "SENSOR-AFT": [0.2, 0.2, 0.1],
    "RACK-AFT": [0.8, 0.5, 0.5],
}

BASE_WEIGHTS = {
    "FUS-ROOT": 950.0,
    "FUS-FWD": 320.0,
    "FUS-MID": 330.0,
    "FUS-AFT": 310.0,
    "FRAME-FWD": 48.0,
    "COVER-FWD": 12.0,
    "SENSOR-FWD": 2.5,
    "PLACARD-FWD": 1.2,
    "BRACKET-FWD": 8.0,
    "FRAME-MID": 48.0,
    "COVER-MID": 12.0,
    "SENSOR-MID": 2.5,
    "RACK-MID": 18.0,
    "FRAME-AFT": 48.0,
    "COVER-AFT": 12.0,
    "SENSOR-AFT": 2.5,
    "RACK-AFT": 18.0,
}

EXPECTED_FASTENERS = [
    {
        "id": "FST-001",
        "part_a": "FUS-ROOT",
        "part_b": "FUS-FWD",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "根舱段与前舱段主连接",
    },
    {
        "id": "FST-002",
        "part_a": "FUS-ROOT",
        "part_b": "FUS-MID",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "根舱段与中舱段主连接",
    },
    {
        "id": "FST-003",
        "part_a": "FUS-ROOT",
        "part_b": "FUS-AFT",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "根舱段与后舱段主连接",
    },
    {
        "id": "FST-004",
        "part_a": "FUS-FWD",
        "part_b": "FRAME-FWD",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "前舱段与承力框连接",
    },
    {
        "id": "FST-005",
        "part_a": "FUS-MID",
        "part_b": "FRAME-MID",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "中舱段与承力框连接",
    },
    {
        "id": "FST-006",
        "part_a": "FUS-AFT",
        "part_b": "FRAME-AFT",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "后舱段与承力框连接",
    },
    {
        "id": "FST-007",
        "part_a": "FRAME-FWD",
        "part_b": "COVER-FWD",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "前舱检修口盖固定",
    },
    {
        "id": "FST-008",
        "part_a": "FRAME-MID",
        "part_b": "COVER-MID",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "中舱检修口盖固定",
    },
    {
        "id": "FST-009",
        "part_a": "FRAME-AFT",
        "part_b": "COVER-AFT",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "后舱检修口盖固定",
    },
    {
        "id": "FST-010",
        "part_a": "FUS-FWD",
        "part_b": "BRACKET-FWD",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "前舱支撑支架紧固件，生成基准中故意漏项",
    },
    {
        "id": "FST-011",
        "part_a": "FUS-MID",
        "part_b": "RACK-MID",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "中舱设备架固定",
    },
    {
        "id": "FST-012",
        "part_a": "FUS-AFT",
        "part_b": "RACK-AFT",
        "face_a": "TOP",
        "face_b": "BOTTOM",
        "note": "后舱设备架固定",
    },
]

MISSING_FASTENER_ID = "FST-010"


def _subseed(seed: int, salt: int) -> int:
    return (seed * 1_000_003 + salt) & 0x7FFFFFFF


def _jitter(rng: random.Random, amplitude: float) -> float:
    return round(rng.uniform(-amplitude, amplitude), 4)


def _build_components(seed: int) -> List[Dict[str, Any]]:
    rng = random.Random(_subseed(seed, 11))
    components: List[Dict[str, Any]] = []
    for component_id in sorted(PART_PARENTS):
        base = BASE_WEIGHTS[component_id]
        weight = max(0.1, round(base + _jitter(rng, max(0.01, base * 0.03)), 3))
        position = list(PART_POSITIONS[component_id])
        position = [
            round(value + _jitter(rng, 0.004), 4) for value in position
        ]
        rotation = [
            _jitter(rng, 1.2),
            _jitter(rng, 1.2),
            _jitter(rng, 1.2),
        ]
        if component_id == "FUS-ROOT":
            rotation = [0.0, 0.0, 0.0]
        if component_id == "FRAME-FWD":
            rotation = [24.0, 0.0, 0.0]
        size = [
            round(value + _jitter(rng, 0.003), 4)
            for value in PART_SIZES[component_id]
        ]
        components.append(
            {
                "id": component_id,
                "parent_id": PART_PARENTS[component_id],
                "name": PART_NAMES[component_id],
                "weight_kg": weight,
                "pose": {
                    "position_m": position,
                    "rotation_deg": rotation,
                },
                "bbox": {
                    "size_m": size,
                    "center_m": position,
                },
            }
        )
    return components


def _build_support_contacts() -> List[Dict[str, Any]]:
    contacts: List[Dict[str, Any]] = []
    for index, component_id in enumerate(sorted(PART_PARENTS), start=1):
        parent_id = PART_PARENTS[component_id]
        if parent_id is None:
            continue
        contacts.append(
            {
                "id": f"SC-{index:03d}",
                "child_id": component_id,
                "parent_id": parent_id,
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 8.0,
            }
        )
    return contacts


def _build_fasteners() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    actual = [
        dict(record)
        for record in EXPECTED_FASTENERS
        if record["id"] != MISSING_FASTENER_ID
    ]
    actual.append(
        {
            "id": "FST-ERR-901",
            "part_a": "COVER-FWD",
            "part_b": "FRAME-MID",
            "face_a": "LEFT",
            "face_b": "RIGHT",
            "note": "错误跨舱段连接，用于连通冲突归因核验",
        }
    )
    actual.sort(key=lambda item: item["id"])
    expected = [dict(record) for record in EXPECTED_FASTENERS]
    expected.sort(key=lambda item: item["id"])
    return actual, expected


def _build_disassembly_order() -> List[Dict[str, Any]]:
    return [
        {
            "step": 1,
            "component_id": "COVER-FWD",
            "action": "remove",
            "requires_removed": [],
        },
        {
            "step": 2,
            "component_id": "SENSOR-FWD",
            "action": "remove",
            "requires_removed": ["COVER-FWD"],
        },
        {
            "step": 3,
            "component_id": "COVER-MID",
            "action": "remove",
            "requires_removed": [],
        },
        {
            "step": 4,
            "component_id": "COVER-AFT",
            "action": "remove",
            "requires_removed": [],
        },
    ]


def _expected_reachability() -> Dict[str, Dict[str, Any]]:
    removed = {
        "COVER-FWD": 1,
        "SENSOR-FWD": 2,
        "COVER-MID": 3,
        "COVER-AFT": 4,
    }
    blocked = {
        "PLACARD-FWD": ("COVER-FWD", 1),
        "SENSOR-MID": ("COVER-MID", 3),
        "SENSOR-AFT": ("COVER-AFT", 4),
    }
    expected: Dict[str, Dict[str, Any]] = {}
    for component_id in sorted(PART_PARENTS):
        if component_id in removed:
            expected[component_id] = {
                "status": "removed",
                "reachable": None,
                "blocking_component_id": None,
                "removal_step": removed[component_id],
            }
        elif component_id in blocked:
            blocker, step = blocked[component_id]
            expected[component_id] = {
                "status": "blocked",
                "reachable": False,
                "blocking_component_id": blocker,
                "removal_step": step,
            }
        else:
            expected[component_id] = {
                "status": "accessible",
                "reachable": True,
                "blocking_component_id": None,
                "removal_step": None,
            }
    return expected


def _support_contact_id(child_id: str) -> str:
    for index, component_id in enumerate(sorted(PART_PARENTS), start=1):
        if component_id == child_id:
            return f"SC-{index:03d}"
    raise KeyError(child_id)


def generate_benchmark(seed: int = 20261205) -> Dict[str, Any]:
    actual_fasteners, expected_fasteners = _build_fasteners()
    model = {
        "schema_version": "1.0",
        "seed": seed,
        "root_id": "FUS-ROOT",
        "gravity": [0.0, 0.0, -1.0],
        "components": _build_components(seed),
        "support_contacts": _build_support_contacts(),
        "fasteners": actual_fasteners,
        "disassembly_order": _build_disassembly_order(),
    }

    dangling_source = "FRAME-FWD"
    dangling_components = ["COVER-FWD", "FRAME-FWD", "PLACARD-FWD", "SENSOR-FWD"]
    conflict_pair = ["COVER-FWD", "FRAME-MID"]
    expected_reachability = _expected_reachability()
    blocked_truth = [
        {
            "component_id": component_id,
            "blocking_component_id": item["blocking_component_id"],
            "removal_step": item["removal_step"],
        }
        for component_id, item in expected_reachability.items()
        if item["status"] == "blocked"
    ]

    defects = [
        {
            "defect_id": "DEF-001",
            "type": "DANGLING_SUPPORT",
            "component_id": dangling_source,
            "support_contact_id": _support_contact_id(dangling_source),
            "cause": "ASSEMBLY_POSE",
            "affected_components": dangling_components,
            "description": "承力框姿态滚转角错误，接触面不再承担自下而上的载荷",
        },
        {
            "defect_id": "DEF-002",
            "type": "CONNECTIVITY_CONFLICT",
            "component_id": conflict_pair[0],
            "component_ids": conflict_pair,
            "component_pair": conflict_pair,
            "fastener_id": "FST-ERR-901",
            "fastener_ids": ["FST-ERR-901"],
            "description": "口盖与中舱承力框的错误跨分支紧固连接",
        },
        {
            "defect_id": "DEF-003",
            "type": "FASTENER_MISSING",
            "component_id": "BRACKET-FWD",
            "component_pair": ["FUS-FWD", "BRACKET-FWD"],
            "expected_fastener_id": MISSING_FASTENER_ID,
            "expected_fastener": next(
                dict(item)
                for item in expected_fasteners
                if item["id"] == MISSING_FASTENER_ID
            ),
            "description": "支撑支架与舱段之间的紧固件记录漏项",
        },
    ]
    for index, blocked in enumerate(blocked_truth, start=4):
        defects.append(
            {
                "defect_id": f"DEF-{index:03d}",
                "type": "REACHABILITY_BLOCKED",
                "component_id": blocked["component_id"],
                "blocking_component_id": blocked["blocking_component_id"],
                "removal_step": blocked["removal_step"],
                "description": "拆装顺序移除中间件后，目标部件检修通道被阻断",
            }
        )

    expected = {
        "dangling_source_ids": [dangling_source],
        "dangling_component_ids": dangling_components,
        "conflict_pairs": [conflict_pair],
        "conflict_fastener_ids": ["FST-ERR-901"],
        "missing_fasteners": [
            next(
                dict(item)
                for item in expected_fasteners
                if item["id"] == MISSING_FASTENER_ID
            )
        ],
        "reachability": expected_reachability,
    }

    return {
        "seed": seed,
        "model": model,
        "defect_manifest": {
            "seed": seed,
            "root_id": "FUS-ROOT",
            "defect_count": len(defects),
            "defects": defects,
        },
        "expected_fasteners": expected_fasteners,
        "truth": expected,
    }


def write_benchmark(benchmark: Mapping[str, Any], out_dir: str | Path) -> Dict[str, str]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths = {
        "model": output / "assembly_model.json",
        "defect_manifest": output / "defect_manifest.json",
        "expected_fasteners": output / "expected_fasteners.json",
        "truth": output / "truth.json",
    }
    payloads = {
        "model": benchmark["model"],
        "defect_manifest": benchmark["defect_manifest"],
        "expected_fasteners": benchmark["expected_fasteners"],
        "truth": benchmark["truth"],
    }
    for key, Path_obj in paths.items():
        with open(Path_obj, "w", encoding="utf-8") as handle:
            json.dump(payloads[key], handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
    return {key: str(value) for key, value in paths.items()}
