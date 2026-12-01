"""Deterministic, offline sample bundle generation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    CATEGORY_INFO,
    FIXED_SEED,
    HISTOGRAM_BINS,
    MODEL_ALIASES,
    SCHEMA_VERSION,
    SHAPE_DIMENSIONS,
)
from .data import snapshot_fingerprint


def _round_vector(values: np.ndarray) -> list[float]:
    return [round(float(value), 6) for value in values]


def _normalized(values: np.ndarray) -> np.ndarray:
    values = np.maximum(np.asarray(values, dtype=np.float64), 0.0)
    total = float(values.sum())
    if total <= 0:
        return np.full_like(values, 1.0 / len(values))
    return values / total


def _make_histogram(
    rng: np.random.Generator,
    model_index: int,
    category_index: int,
) -> list[float]:
    bins = np.arange(HISTOGRAM_BINS)
    center = (model_index * 2.2 + category_index * 1.4) % 10.0
    sigma = 1.0 + 0.18 * category_index
    circular_distance = np.minimum(
        np.abs(bins - center),
        HISTOGRAM_BINS - np.abs(bins - center),
    )
    smooth = np.exp(-(circular_distance**2) / (2.0 * sigma**2))
    noise = rng.random(HISTOGRAM_BINS) * 0.035
    return _round_vector(_normalized(smooth + noise + 0.008))


def _make_shape(
    rng: np.random.Generator,
    model_index: int,
    category_index: int,
) -> list[float]:
    angle = 2.0 * np.pi * np.arange(SHAPE_DIMENSIONS) / SHAPE_DIMENSIONS
    phase = 0.33 * model_index + 0.21 * category_index
    values = (
        0.46
        + 0.19 * np.sin(angle + phase)
        + 0.10 * np.cos(2.0 * angle + 0.45 * category_index)
        + 0.025 * rng.normal(size=SHAPE_DIMENSIONS)
    )
    return _round_vector(np.clip(values, 0.01, 0.99))


def _perturb_appearance(
    rng: np.random.Generator,
    appearance: dict[str, list[float]],
) -> dict[str, list[float]]:
    hist = np.asarray(appearance["color_histogram"], dtype=np.float64)
    noise = rng.random(HISTOGRAM_BINS)
    noisy_hist = _normalized(0.94 * hist + 0.06 * noise)
    shape = np.asarray(appearance["shape_signature"], dtype=np.float64)
    noisy_shape = np.clip(shape + rng.normal(scale=0.012, size=SHAPE_DIMENSIONS), 0.0, 1.0)
    return {
        "color_histogram": _round_vector(noisy_hist),
        "shape_signature": _round_vector(noisy_shape),
    }


def _orthogonal_appearance() -> dict[str, list[float]]:
    hist = np.zeros(HISTOGRAM_BINS, dtype=np.float64)
    hist[12:16] = 0.25
    # Catalog signatures use [0.01, 0.99]; a negative probe is intentionally a
    # bad photo and therefore receives low shape similarity from every entry.
    shape = np.full(SHAPE_DIMENSIONS, -0.45, dtype=np.float64)
    return {
        "color_histogram": _round_vector(hist),
        "shape_signature": _round_vector(shape),
    }


_MODEL_ORDERS = ("RV-40E", "RV-63E", "RV-110E", "RV-160E")
_MODEL_SHORT = {
    "RV-40E": "RV40E",
    "RV-63E": "RV63E",
    "RV-110E": "RV110E",
    "RV-160E": "RV160E",
}

_CATEGORY_ORDERS = ("END_COVER", "BEARING_COVER", "OIL_SEAL_COVER", "VENT_PLUG")
_CATEGORY_CODES = {
    "END_COVER": "EC",
    "BEARING_COVER": "BC",
    "OIL_SEAL_COVER": "OS",
    "VENT_PLUG": "VP",
}

_CATEGORY_KEYWORDS = {
    "END_COVER": {
        "A": ["渗油", "密封", "输出端", "铸铁", "法兰"],
        "B": ["漏油", "密封", "输出端", "铝合金", "加强筋"],
    },
    "BEARING_COVER": {
        "A": ["轴承", "异响", "磨损", "定位"],
        "B": ["轴承", "高温", "安装孔", "螺栓"],
    },
    "OIL_SEAL_COVER": {
        "A": ["油封", "漏油", "密封", "轴颈"],
        "B": ["油封", "渗油", "轴颈", "磨损"],
    },
    "VENT_PLUG": {
        "A": ["透气", "通气", "高温", "堵塞"],
        "B": ["透气", "通气", "锈蚀", "散热"],
    },
}

_RELATION_INTERVALS = {
    "END_COVER": {
        "A": (0.5, 4.5),
        "B": (1.5, 5.5),
    },
    "BEARING_COVER": {
        "A": (0.5, 999.0),
        "B": (1.0, 999.0),
    },
    "OIL_SEAL_COVER": {
        "A": (0.5, 4.0),
        "B": (1.0, 5.0),
    },
    "VENT_PLUG": {
        "A": (0.5, 8.0),
        "B": (1.0, 8.0),
    },
}


def _build_catalog(rng: np.random.Generator) -> dict[str, Any]:
    models = {
        code: {"aliases": list(aliases)}
        for code, aliases in MODEL_ALIASES.items()
    }
    categories = {
        code: {
            "name": info["name"],
            "aliases": list(info["aliases"]),
        }
        for code, info in CATEGORY_INFO.items()
    }
    accessories: list[dict[str, Any]] = []
    for model_index, model_code in enumerate(_MODEL_ORDERS):
        short = _MODEL_SHORT[model_code]
        for category_index, category_code in enumerate(_CATEGORY_ORDERS):
            category_short = _CATEGORY_CODES[category_code]
            category_name = str(CATEGORY_INFO[category_code]["name"])
            for variant_code, variant in (("01", "A"), ("02", "B")):
                accessory_id = f"ACC-{short}-{category_short}-{variant_code}"
                name = f"{model_code} {category_name} {variant}型"
                accessories.append(
                    {
                        "accessory_id": accessory_id,
                        "name": name,
                        "model_codes": [model_code],
                        "category_code": category_code,
                        "keywords": list(
                            _CATEGORY_KEYWORDS[category_code][variant]
                        ),
                        "appearance": {
                            "color_histogram": _make_histogram(
                                rng, model_index, category_index
                            ),
                            "shape_signature": _make_shape(
                                rng, model_index, category_index
                            ),
                        },
                        "photo_id": f"PHOTO-{short}-{category_short}-{variant_code}",
                        "catalog_page": 10 + model_index * 8 + category_index * 2,
                        "note": "由固定种子生成的图册样本",
                    }
                )

    conflict_appearance = {
        "color_histogram": _make_histogram(rng, 0, 0),
        "shape_signature": _make_shape(rng, 0, 0),
    }
    accessories.append(
        {
            "accessory_id": "ACC-RV40E-EC-CONFLICT",
            "name": "RV-40E 输出端盖 冲突引用型",
            "model_codes": ["RV-40E"],
            "category_code": "END_COVER",
            "keywords": ["裂纹", "密封", "输出端", "加强筋"],
            "appearance": conflict_appearance,
            "photo_id": "PHOTO-RV40E-EC-CONFLICT",
            "catalog_page": 31,
            "note": "关系表中存在两条互相矛盾的版本引用",
        }
    )
    accessories.append(
        {
            "accessory_id": "ACC-RV180E-EC-HIDDEN",
            "name": "RV-180E 输出端盖（元数据缺失）",
            "model_codes": [],
            "category_code": "END_COVER",
            "keywords": [],
            "appearance": {
                "color_histogram": _make_histogram(rng, 3, 0),
                "shape_signature": _make_shape(rng, 3, 0),
            },
            "photo_id": "PHOTO-RV180E-EC-HIDDEN",
            "catalog_page": 52,
            "note": "人工漏召样本：图册元数据缺机型与关键词",
        }
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "seed": FIXED_SEED,
        "source": "offline deterministic sample generator",
        "models": models,
        "categories": categories,
        "appearance_dimensions": {
            "color_histogram": HISTOGRAM_BINS,
            "shape_signature": SHAPE_DIMENSIONS,
        },
        "accessories": accessories,
    }


def _base_relation(
    relation_id: str,
    model_code: str,
    category_code: str,
    accessory_id: str,
    interval: tuple[float, float],
    note: str,
) -> dict[str, Any]:
    return {
        "relation_id": relation_id,
        "model_code": model_code,
        "category_code": category_code,
        "accessory_id": accessory_id,
        "version_min": interval[0],
        "version_max": interval[1],
        "note": note,
    }


def _build_snapshot_v1() -> dict[str, Any]:
    relations: list[dict[str, Any]] = []
    counter = 1
    for model_code in _MODEL_ORDERS:
        short = _MODEL_SHORT[model_code]
        for category_code in _CATEGORY_ORDERS:
            category_short = _CATEGORY_CODES[category_code]
            for variant_code, variant in (("01", "A"), ("02", "B")):
                accessory_id = f"ACC-{short}-{category_short}-{variant_code}"
                relation_id = f"REL-V1-{counter:03d}"
                counter += 1
                relations.append(
                    _base_relation(
                        relation_id,
                        model_code,
                        category_code,
                        accessory_id,
                        _RELATION_INTERVALS[category_code][variant],
                        "基础适配记录",
                    )
                )
    relations.append(
        _base_relation(
            f"REL-V1-{counter:03d}",
            "RV-40E",
            "END_COVER",
            "ACC-RV40E-EC-CONFLICT",
            (1.0, 4.0),
            "冲突引用 A：下界 1.0",
        )
    )
    counter += 1
    relations.append(
        _base_relation(
            f"REL-V1-{counter:03d}",
            "RV-40E",
            "END_COVER",
            "ACC-RV40E-EC-CONFLICT",
            (2.0, 5.0),
            "冲突引用 B：下界 2.0",
        )
    )
    counter += 1
    relations.append(
        _base_relation(
            f"REL-V1-{counter:03d}",
            "RV-180E",
            "END_COVER",
            "ACC-RV180E-EC-HIDDEN",
            (0.5, 4.0),
            "漏召样本的适配记录",
        )
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot_version": "REL-2026.12.02-V1",
        "parent_snapshot_version": None,
        "description": "离线确定性适配关系表快照 V1",
        "relations": relations,
    }


def _build_snapshot_v2(v1: dict[str, Any]) -> dict[str, Any]:
    relations = [
        dict(relation) for relation in v1["relations"]
    ]
    for relation in relations:
        if relation["accessory_id"] == "ACC-RV40E-EC-01":
            relation["version_min"] = 3.0
            relation["version_max"] = 6.0
            relation["note"] = "V2 修订：版本下界调整为 3.0"
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot_version": "REL-2026.12.02-V2",
        "parent_snapshot_version": v1["snapshot_version"],
        "description": "离线确定性适配关系表快照 V2（用于复核旧工单绑定）",
        "relations": relations,
    }


def _work_order(
    order_id: str,
    description: str,
    appearance: dict[str, list[float]] | None,
    *,
    note: str,
) -> dict[str, Any]:
    order: dict[str, Any] = {
        "order_id": order_id,
        "description": description,
    }
    if appearance is not None:
        order["query_appearance"] = appearance
    order["note"] = note
    return order


def _build_work_orders(
    catalog: dict[str, Any],
    rng: np.random.Generator,
) -> list[dict[str, Any]]:
    accessories = {
        accessory["accessory_id"]: accessory
        for accessory in catalog["accessories"]
    }
    appearance_ec02 = _perturb_appearance(
        rng, accessories["ACC-RV40E-EC-02"]["appearance"]
    )
    appearance_os = _perturb_appearance(
        rng, accessories["ACC-RV63E-OS-01"]["appearance"]
    )
    appearance_ec110 = _perturb_appearance(
        rng, accessories["ACC-RV110E-EC-01"]["appearance"]
    )
    appearance_conflict = _perturb_appearance(
        rng, accessories["ACC-RV40E-EC-CONFLICT"]["appearance"]
    )
    appearance_bc = _perturb_appearance(
        rng, accessories["ACC-RV63E-BC-01"]["appearance"]
    )
    return [
        _work_order(
            "WO-001",
            "RV40E减速机输出端盖渗油，V2-V4批次，需更换端盖",
            appearance_ec02,
            note="正常工单：双路召回后包含完整链与冲突断链候选",
        ),
        _work_order(
            "WO-002",
            "RV-63E 减速机油封盖漏油，版本V1，请更换",
            appearance_os,
            note="别名机型、油封盖类别与精确版本",
        ),
        _work_order(
            "WO-003",
            "RV110E 输出端盖密封失效，V6-V7 批次",
            appearance_ec110,
            note="两路有召回，但该机型端盖关系记录均不覆盖查询版本",
        ),
        _work_order(
            "WO-004",
            "RV-40-E 端盖 V3 批，裂纹需更换",
            appearance_conflict,
            note="冲突候选必须列出全部互相矛盾的适配记录",
        ),
        _work_order(
            "WO-005",
            "RV180E 输出端盖 V2 批次更换",
            _orthogonal_appearance(),
            note="人工漏召：外观签名与图册均不相交，文本元数据也缺失",
        ),
        _work_order(
            "WO-006",
            "RV40E减速机 V2 批，渗油严重，请更换配件",
            appearance_ec02,
            note="缺少部件类别，应返回 E_QUERY 并指明 category",
        ),
        _work_order(
            "WO-007",
            "输出端盖 V3 批，渗油，需要更换",
            appearance_ec02,
            note="缺机机型，应返回 E_QUERY 并指明 model",
        ),
        _work_order(
            "WO-008",
            "63E 减速机轴承端盖 V2以上，有异响",
            appearance_bc,
            note="短别名、轴承盖类别与开放上界版本约束",
        ),
    ]


def _build_relevance_samples(work_orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "sample_id": "REL-WO-001",
            "order_id": "WO-001",
            "relevant_accessory_ids": [
                "ACC-RV40E-EC-01",
                "ACC-RV40E-EC-02",
            ],
            "expected": {
                "coverage_status": "covered",
                "expected_chain_status": {
                    "ACC-RV40E-EC-01": "complete",
                    "ACC-RV40E-EC-02": "complete",
                    "ACC-RV40E-EC-CONFLICT": "reference_conflict",
                },
                "expected_first_complete_accessory_id": "ACC-RV40E-EC-02",
                "complete_before_broken": True,
                "expect_dual_route_for": ["ACC-RV40E-EC-02"],
            },
            "notes": "外观查询来自 EC-02，文本命中 RV-40E 端盖；冲突引用型仅作断链证据。",
        },
        {
            "sample_id": "REL-WO-002",
            "order_id": "WO-002",
            "relevant_accessory_ids": ["ACC-RV63E-OS-01"],
            "expected": {
                "coverage_status": "covered",
                "expected_chain_status": {"ACC-RV63E-OS-01": "complete"},
                "complete_before_broken": True,
            },
            "notes": "精确 V1 版本。",
        },
        {
            "sample_id": "REL-WO-003",
            "order_id": "WO-003",
            "relevant_accessory_ids": ["ACC-RV110E-EC-01"],
            "expected": {
                "coverage_status": "all_chains_broken",
                "expected_chain_status": {
                    "ACC-RV110E-EC-01": "version_not_covered",
                    "ACC-RV110E-EC-02": "version_not_covered",
                },
                "complete_before_broken": True,
            },
            "notes": "查询 V6-V7 超出该机型端盖记录的最大覆盖区间。",
        },
        {
            "sample_id": "REL-WO-004",
            "order_id": "WO-004",
            "relevant_accessory_ids": [
                "ACC-RV40E-EC-01",
                "ACC-RV40E-EC-02",
            ],
            "expected": {
                "coverage_status": "covered",
                "expected_chain_status": {
                    "ACC-RV40E-EC-CONFLICT": "reference_conflict",
                },
                "expected_conflict_record_ids": [
                    "REL-V1-033",
                    "REL-V1-034",
                ],
                "complete_before_broken": True,
            },
            "notes": "冲突候选需保留两条记录的全部证据。",
        },
        {
            "sample_id": "REL-WO-005",
            "order_id": "WO-005",
            "relevant_accessory_ids": ["ACC-RV180E-EC-HIDDEN"],
            "expected": {
                "coverage_status": "both_miss",
                "appearance_hit": False,
                "text_hit": False,
                "expect_recalled": False,
                "complete_before_broken": True,
            },
            "notes": "人工标注的漏召案例：查询图与图册色阶不相交，隐藏配件元数据缺机型/关键词。",
        },
        {
            "sample_id": "REL-WO-006",
            "order_id": "WO-006",
            "expected": {
                "error_code": "E_QUERY",
                "missing": ["category"],
            },
            "notes": "缺少部件类别。",
        },
        {
            "sample_id": "REL-WO-007",
            "order_id": "WO-007",
            "expected": {
                "error_code": "E_QUERY",
                "missing": ["model"],
            },
            "notes": "缺少机型。",
        },
        {
            "sample_id": "REL-WO-008",
            "order_id": "WO-008",
            "relevant_accessory_ids": ["ACC-RV63E-BC-01"],
            "expected": {
                "coverage_status": "covered",
                "expected_chain_status": {"ACC-RV63E-BC-01": "complete"},
                "complete_before_broken": True,
            },
            "notes": "短别名 63E 与 V2 以上开放区间。",
        },
    ]


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )


def generate_samples(
    output_dir: str | Path = "data",
    *,
    seed: int = FIXED_SEED,
) -> dict[str, Any]:
    """Generate all deterministic sample files and return their manifest."""

    rng = np.random.default_rng(seed)
    catalog = _build_catalog(rng)
    snapshot_v1 = _build_snapshot_v1()
    snapshot_v2 = _build_snapshot_v2(snapshot_v1)
    work_orders = _build_work_orders(catalog, rng)
    relevance_samples = _build_relevance_samples(work_orders)

    directory = Path(output_dir)
    files = {
        "catalog": directory / "catalog.json",
        "snapshot_v1": directory / "adaptation_snapshot_v1.json",
        "snapshot_v2": directory / "adaptation_snapshot_v2.json",
        "snapshot": directory / "snapshot.json",
        "work_orders": directory / "work_orders.json",
        "relevance_samples": directory / "relevance_samples.json",
        "manifest": directory / "manifest.json",
    }
    _write_json(files["catalog"], catalog)
    _write_json(files["snapshot_v1"], snapshot_v1)
    _write_json(files["snapshot_v2"], snapshot_v2)
    _write_json(files["snapshot"], snapshot_v1)
    _write_json(
        files["work_orders"],
        {
            "schema_version": SCHEMA_VERSION,
            "seed": seed,
            "orders": work_orders,
        },
    )
    _write_json(
        files["relevance_samples"],
        {
            "schema_version": SCHEMA_VERSION,
            "sample_kind": "human_labeled_query_accessory_relevance",
            "samples": relevance_samples,
        },
    )
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "catalog_accessory_count": len(catalog["accessories"]),
        "snapshot_v1_version": snapshot_v1["snapshot_version"],
        "snapshot_v1_fingerprint": snapshot_fingerprint(snapshot_v1),
        "snapshot_v2_version": snapshot_v2["snapshot_version"],
        "snapshot_v2_fingerprint": snapshot_fingerprint(snapshot_v2),
        "work_order_count": len(work_orders),
        "relevance_sample_count": len(relevance_samples),
        "files": {
            key: str(path.relative_to(directory))
            for key, path in files.items()
            if key != "manifest"
        },
    }
    _write_json(files["manifest"], manifest)
    return manifest
