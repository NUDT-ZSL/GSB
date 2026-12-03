"""Deterministic interview samples and ground-truth annotations."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

from .determinism import select_variant


def _base_elements() -> list[dict[str, Any]]:
    return [
        {
            "element_id": "B01",
            "kind": "building",
            "side": "south",
            "floors": [3, 4],
            "depth_m": [8, 10],
            "width_m": [12, 15],
            "setback_m": [0, 1],
            "spacing_m": [0.5, 1.0],
            "material": "brick",
            "material_missing": False,
            "source_descriptions": ["D01"],
            "description_template": (
                "南侧沿街有三到四层连续砖楼，底层有骑楼；"
                "进深8到10米，面宽12到15米，退让0到1米，间距0.5到1米；材质为红砖。"
            ),
        },
        {
            "element_id": "B02",
            "kind": "building",
            "side": "north",
            "floors": [2, 3],
            "depth_m": [7, 9],
            "width_m": [10, 13],
            "setback_m": [1, 2],
            "spacing_m": [0.5, 1.0],
            "material": "grey_brick",
            "material_missing": False,
            "source_descriptions": ["D02"],
            "description_template": (
                "北侧沿街为二到三层灰砖商铺；进深7到9米，面宽10到13米，"
                "退让1到2米，间距0.5到1米。"
            ),
        },
        {
            "element_id": "O01",
            "kind": "open_space",
            "side": "west_end",
            "floors": None,
            "depth_m": [5, 7],
            "width_m": [6, 8],
            "setback_m": [0, 0],
            "spacing_m": [0, 0],
            "material": "permeable_brick",
            "material_missing": False,
            "source_descriptions": ["D03"],
            "description_template": (
                "西端尽头留一块能晒太阳的空地，面宽6到8米，进深5到7米，材质为透水砖。"
            ),
        },
    ]


_STREET_DESCRIPTION = "街道宽度4到6米，北口收窄成一车宽。"


def _clean_spec() -> dict[str, Any]:
    return {
        "sample_id": "sample_clean",
        "street": {
            "axis": "EW",
            "axis_label": "东西向",
            "width_m": [4, 6],
            "source_descriptions": ["D04"],
        },
        "elements": _base_elements(),
        "extra_descriptions": [],
        "degradations": [],
        "expected_conflicts": [],
        "missing_material_element_ids": [],
    }


def _interval_conflict_spec() -> dict[str, Any]:
    spec = _clean_spec()
    spec["sample_id"] = "sample_interval_conflict"
    spec["degradations"] = ["interval_conflict"]
    spec["extra_descriptions"] = [
        {
            "entry_id": "D05",
            "element_ids": ["B01"],
            "text": "同一栋楼另一户回忆进深5到6米，层数是五到六层，面宽12到15米。",
        }
    ]
    for element in spec["elements"]:
        if element["element_id"] == "B01":
            element["source_descriptions"].append("D05")
    spec["expected_conflicts"] = [
        {
            "conflict_id": "CF001",
            "element_id": "B01",
            "parameter": "depth_m",
            "kind": "interval_disjoint",
            "values": [{"min": 8, "max": 10}, {"min": 5, "max": 6}],
            "source_entries": ["D01", "D05"],
        },
        {
            "conflict_id": "CF002",
            "element_id": "B01",
            "parameter": "floors",
            "kind": "interval_disjoint",
            "values": [{"min": 3, "max": 4}, {"min": 5, "max": 6}],
            "source_entries": ["D01", "D05"],
        },
    ]
    return spec


def _direction_conflict_spec() -> dict[str, Any]:
    spec = _clean_spec()
    spec["sample_id"] = "sample_direction_conflict"
    spec["degradations"] = ["street_direction_conflict"]
    spec["extra_descriptions"] = [
        {
            "entry_id": "D05",
            "element_ids": [],
            "text": "另有居民认为街道其实是南北向，与前面记录的东西向不一致。",
        }
    ]
    spec["street"]["source_descriptions"].append("D05")
    spec["expected_conflicts"] = [
        {
            "conflict_id": "CF001",
            "element_id": "STREET-001",
            "parameter": "axis",
            "kind": "street_direction_conflict",
            "values": [
                {"axis": "EW", "axis_label": "东西向"},
                {"axis": "NS", "axis_label": "南北向"},
            ],
            "source_entries": ["META001", "D05"],
        }
    ]
    return spec


def _material_missing_spec() -> dict[str, Any]:
    spec = _clean_spec()
    spec["sample_id"] = "sample_material_missing"
    spec["degradations"] = ["material_missing"]
    for element in spec["elements"]:
        if element["kind"] == "building":
            element["material"] = None
            element["material_missing"] = True
        if element["element_id"] == "B01":
            element["description_template"] = (
                "南侧沿街有三到四层连续沿街建筑，底层有骑楼；"
                "进深8到10米，面宽12到15米，退让0到1米，间距0.5到1米。"
            )
        elif element["element_id"] == "B02":
            element["description_template"] = (
                "北侧沿街为二到三层商铺；进深7到9米，面宽10到13米，"
                "退让1到2米，间距0.5到1米。"
            )
        elif element["element_id"] == "O01":
            element["material"] = None
            element["material_missing"] = True
            element["description_template"] = (
                "西端尽头留一块能晒太阳的空地，面宽6到8米，进深5到7米。"
            )
    spec["missing_material_element_ids"] = ["B01", "B02", "O01"]
    spec["degradations"] = ["material_missing"]
    return spec


def all_specs() -> list[dict[str, Any]]:
    return [
        _clean_spec(),
        _interval_conflict_spec(),
        _direction_conflict_spec(),
        _material_missing_spec(),
    ]


def build_custom_spec(
    *,
    name: str,
    degradations: Iterable[str],
) -> dict[str, Any]:
    degradations_list = [item.strip() for item in degradations if item.strip()]
    allowed = {"interval_conflict", "street_direction_conflict", "material_missing"}
    unknown = [item for item in degradations_list if item not in allowed]
    if unknown:
        raise ValueError(f"unknown degradations: {', '.join(unknown)}")

    spec = _clean_spec()
    spec["sample_id"] = name
    spec["degradations"] = degradations_list
    spec["extra_descriptions"] = []

    if "material_missing" in degradations_list:
        missing = _material_missing_spec()
        for element in spec["elements"]:
            source = next(item for item in missing["elements"] if item["element_id"] == element["element_id"])
            element["material"] = source["material"]
            element["material_missing"] = source["material_missing"]
            element["description_template"] = source["description_template"]
        spec["missing_material_element_ids"] = list(missing["missing_material_element_ids"])

    if "interval_conflict" in degradations_list:
        extra = _interval_conflict_spec()["extra_descriptions"][0]
        spec["extra_descriptions"].append(deepcopy(extra))
        spec["expected_conflicts"].extend(
            deepcopy(_interval_conflict_spec()["expected_conflicts"])
        )
        for element in spec["elements"]:
            if element["element_id"] == "B01" and "D05" not in element["source_descriptions"]:
                element["source_descriptions"].append("D05")

    if "street_direction_conflict" in degradations_list:
        extra = _direction_conflict_spec()["extra_descriptions"][0]
        spec["extra_descriptions"].append(deepcopy(extra))
        spec["expected_conflicts"].extend(
            deepcopy(_direction_conflict_spec()["expected_conflicts"])
        )
        if "D05" not in spec["street"]["source_descriptions"]:
            spec["street"]["source_descriptions"].append("D05")

    # Renumber conflicts in the same order as the parser: element conflicts
    # sorted by element id and parameter, then street conflicts.
    ordered = sorted(
        [item for item in spec["expected_conflicts"] if item["element_id"] != "STREET-001"],
        key=lambda item: (item["element_id"], item["parameter"]),
    ) + [item for item in spec["expected_conflicts"] if item["element_id"] == "STREET-001"]
    for index, conflict in enumerate(ordered, start=1):
        conflict["conflict_id"] = f"CF{index:03d}"
    spec["expected_conflicts"] = ordered
    return spec


def render_sample_text(spec: dict[str, Any], seed: int) -> str:
    """Render a deterministic natural-language interview with stable ids."""

    lines = [
        f"# 街巷更新访谈样本：{spec['sample_id']}",
        f"# 本地构造样本，固定随机种子 seed={seed}",
        f"访谈编号: {spec['sample_id']}",
        f"街道走向: {spec['street']['axis_label']}",
        f"地点: 社区街巷更新座谈记录（本地样本）",
    ]
    for index, element in enumerate(spec["elements"], start=1):
        lines.append(
            f"描述 D{index:02d} [{element['element_id']}]: {element['description_template']}"
        )
    street_entry = f"D{len(spec['elements']) + 1:02d}"
    lines.append(f"描述 {street_entry} [STREET-001]: {_STREET_DESCRIPTION}")
    for extra in spec["extra_descriptions"]:
        prefix = f"描述 {extra['entry_id']}"
        if extra["element_ids"]:
            prefix += " [" + "] [".join(extra["element_ids"]) + "]"
        lines.append(f"{prefix}: {extra['text']}")
    return "\n".join(lines) + "\n"


def render_labels(spec: dict[str, Any], seed: int, text_file_name: str) -> dict[str, Any]:
    elements = []
    for element in spec["elements"]:
        is_open_space = element["kind"] == "open_space"
        item = {
            "element_id": element["element_id"],
            "kind": element["kind"],
            "side": element["side"],
            "floors": None if is_open_space else _interval_or_none(element["floors"], "count"),
            "depth_m": _interval_or_none(element["depth_m"]),
            "width_m": _interval_or_none(element["width_m"]),
            "setback_m": None if is_open_space else _interval_or_none(element["setback_m"]),
            "spacing_m": None if is_open_space else _interval_or_none(element["spacing_m"]),
            "material": element["material"],
            "material_missing": bool(element["material_missing"]),
            "source_descriptions": list(element["source_descriptions"]),
        }
        elements.append(item)

    conflicts = []
    for conflict in spec["expected_conflicts"]:
        selected_index = select_variant(
            seed,
            (conflict["element_id"], conflict["parameter"]),
            [0] * len(conflict["values"]),
        )
        conflicts.append(
            {
                **deepcopy(conflict),
                "expected_selected_value": deepcopy(conflict["values"][min(selected_index, len(conflict["values"]) - 1)]),
                "selection_rule": "SHA-256 stable fraction on seed + element_id + parameter",
            }
        )

    labels = {
        "schema_version": "1.0",
        "sample_id": spec["sample_id"],
        "seed": seed,
        "text_file": text_file_name,
        "degradations": list(spec["degradations"]),
        "street": {
            "street_id": "STREET-001",
            "axis": spec["street"]["axis"],
            "axis_label": spec["street"]["axis_label"],
            "width_m": _interval_or_none(spec["street"]["width_m"]),
            "source_descriptions": list(spec["street"]["source_descriptions"]),
        },
        "elements": elements,
        "expected_element_ids": [item["element_id"] for item in elements],
        "conflicts": conflicts,
        "missing_material_element_ids": list(spec["missing_material_element_ids"]),
        "notes": (
            "标注真值由样本规格直接构造，不通过被测解析器回填；"
            "区间冲突保留两侧取值，场景侧取值由固定种子决定并必须在报告中回溯。"
        ),
    }
    return labels


def generate_sample_pack(output_dir: str | Path, seed: int) -> dict[str, Any]:
    output_dir = Path(output_dir)
    labels_dir = output_dir / "labels"
    output_dir.mkdir(parents=True, exist_ok=True)
    labels_dir.mkdir(parents=True, exist_ok=True)
    index_items = []
    for spec in all_specs():
        text_file = output_dir / f"{spec['sample_id']}.txt"
        label_file = labels_dir / f"{spec['sample_id']}.json"
        text = render_sample_text(spec, seed)
        labels = render_labels(spec, seed, text_file.name)
        text_file.write_text(text, encoding="utf-8")
        label_file.write_text(
            json.dumps(labels, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        index_items.append(
            {
                "sample_id": spec["sample_id"],
                "text_file": text_file.name,
                "label_file": f"labels/{label_file.name}",
                "degradations": list(spec["degradations"]),
            }
        )
    index = {
        "schema_version": "1.0",
        "generator": "streetscene.samples",
        "seed": seed,
        "samples": index_items,
        "degradation_types": [
            "interval_conflict",
            "street_direction_conflict",
            "material_missing",
        ],
    }
    (output_dir / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return index


def generate_custom_sample(
    output_dir: str | Path,
    seed: int,
    *,
    name: str,
    degradations: Iterable[str],
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    labels_dir = output_dir / "labels"
    output_dir.mkdir(parents=True, exist_ok=True)
    labels_dir.mkdir(parents=True, exist_ok=True)
    spec = build_custom_spec(name=name, degradations=degradations)
    text_file = output_dir / f"{name}.txt"
    label_file = labels_dir / f"{name}.json"
    text_file.write_text(render_sample_text(spec, seed), encoding="utf-8")
    labels = render_labels(spec, seed, text_file.name)
    label_file.write_text(
        json.dumps(labels, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        "sample_id": name,
        "text_file": str(text_file),
        "label_file": str(label_file),
        "degradations": list(spec["degradations"]),
    }


def find_truth_file(input_path: Path) -> Path | None:
    candidates = [
        input_path.parent / "labels" / f"{input_path.stem}.json",
        input_path.parent / f"{input_path.stem}.labels.json",
        input_path.parent / f"{input_path.stem}.truth.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _interval_or_none(values: Any, unit: str = "m") -> dict[str, Any] | None:
    if values is None:
        return None
    return {
        "min": float(values[0]),
        "max": float(values[1]),
        "unit": unit,
    }

