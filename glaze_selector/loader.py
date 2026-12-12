from __future__ import annotations

import csv
import gzip
import itertools
import json
import math
import os
from array import array
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

import numpy as np

from .models import (
    BatchData,
    ColorAggregate,
    Demand,
    Material,
    RecipeMetrics,
    RecipeTable,
)
from .text import (
    as_bool,
    as_float,
    first,
    norm_key,
    parse_color,
    parse_mapping,
    parse_number_pair,
    parse_price,
    parse_stock_kg,
    parse_transparency,
)


class InputError(RuntimeError):
    pass


RECIPE_ID_ALIASES = (
    "recipe_id",
    "formula_id",
    "recipe_no",
    "formula_no",
    "formula_code",
    "recipe_code",
    "id",
    "配方编号",
    "配方id",
    "配方号",
    "编号",
)
MATERIAL_ID_ALIASES = (
    "material_id",
    "component_id",
    "component_name",
    "material",
    "material_name",
    "raw_material_id",
    "ingredient_id",
    "oxide_id",
    "原料编号",
    "原料id",
    "物料编号",
    "组分编号",
    "氧化物",
    "原料名称",
    "组分名称",
    "id",
)
RATIO_ALIASES = (
    "ratio",
    "amount",
    "parts",
    "proportion",
    "fraction",
    "weight",
    "percentage",
    "content",
    "wt_pct",
    "wt_percent",
    "质量分数",
    "重量份",
    "配比",
    "比例",
    "含量",
    "份数",
    "重量",
)
COMPONENT_CONTAINER_ALIASES = (
    "components",
    "composition",
    "formula",
    "materials",
    "material_ratios",
    "oxide_components",
    "oxides",
    "组分",
    "配比",
    "配方",
    "原料配比",
    "氧化物组分",
    "氧化物组成",
)
TEMP_ALIASES = (
    "firing_temperature",
    "firing_temp",
    "fire_temp",
    "temperature",
    "temp",
    "temp_c",
    "烧成温度",
    "烧成温度c",
    "温度",
    "窑温",
)
TEMP_MIN_ALIASES = (
    "firing_temp_min",
    "temperature_min",
    "temp_min",
    "烧成温度下限",
    "温度下限",
)
TEMP_MAX_ALIASES = (
    "firing_temp_max",
    "temperature_max",
    "temp_max",
    "烧成温度上限",
    "温度上限",
)
TRANSPARENCY_ALIASES = (
    "transparency",
    "transparency_grade",
    "transparency_level",
    "clarity",
    "透明度",
    "透明度等级",
)
LEAD_ALIASES = (
    "contains_lead",
    "has_lead",
    "leaded",
    "lead_content",
    "pb_content",
    "含铅",
    "是否含铅",
    "铅含量",
)
ATMOSPHERE_ALIASES = (
    "atmosphere",
    "kiln_atmosphere",
    "firing_atmosphere",
    "气氛",
    "烧成气氛",
)
PIECE_MASS_ALIASES = (
    "piece_mass_kg",
    "unit_mass_kg",
    "piece_weight_kg",
    "single_piece_kg",
    "单件质量kg",
    "单件重量kg",
    "单件耗釉kg",
    "单件耗用量kg",
)
DEFECT_RATE_ALIASES = (
    "defect_rate",
    "defect_ratio",
    "reject_rate",
    "缺陷率",
    "不良率",
)
MATERIAL_PRICE_ALIASES = (
    "unit_price",
    "price",
    "price_per_kg",
    "unit_cost",
    "元kg",
    "单价",
    "原料单价",
    "价格",
)
STOCK_ALIASES = (
    "stock_kg",
    "stock",
    "inventory_kg",
    "available_kg",
    "available_stock_kg",
    "available_stock",
    "库存kg",
    "库存",
    "可用量kg",
    "可用库存",
)
SAMPLE_ID_ALIASES = (
    "sample_id",
    "swatch_id",
    "test_piece_id",
    "specimen_id",
    "id",
    "试片编号",
    "试片id",
    "编号",
)
BATCH_ID_ALIASES = (
    "batch_id",
    "firing_batch",
    "firing_batch_id",
    "kiln_batch",
    "batch",
    "烧成批次",
    "批次",
    "窑次",
)
DEMAND_ID_ALIASES = (
    "demand_id",
    "requirement_id",
    "request_id",
    "request_no",
    "order_id",
    "id",
    "选釉需求编号",
    "需求编号",
    "需求id",
    "编号",
)
DELTA_E_ALIASES = (
    "allowed_delta_e",
    "delta_e_max",
    "max_delta_e",
    "color_tolerance",
    "color_difference_limit",
    "delta_e",
    "deltae",
    "color_diff",
    "允许色差",
    "色差上限",
    "色差允许值",
)
COST_CAP_ALIASES = (
    "cost_cap",
    "max_unit_cost",
    "unit_cost_cap",
    "max_cost",
    "cost_limit",
    "cost_max",
    "unit_cost_limit",
    "单件成本上限",
    "成本上限",
    "最高单件成本",
)
DEMAND_TEMP_MIN_ALIASES = (
    "temp_min",
    "min_temp",
    "temperature_min",
    "firing_temp_min",
    "温度下限",
    "温度带下限",
)
DEMAND_TEMP_MAX_ALIASES = (
    "temp_max",
    "max_temp",
    "temperature_max",
    "firing_temp_max",
    "温度上限",
    "温度带上限",
)
TRANSPARENCY_REQ_ALIASES = (
    "transparency_requirement",
    "required_transparency",
    "min_transparency",
    "transparency_min",
    "transparency",
    "透明度要求",
    "最低透明度",
)
ALLOW_LEAD_ALIASES = (
    "allow_lead",
    "lead_allowed",
    "contains_lead_allowed",
    "lead",
    "是否允许含铅",
    "允许含铅",
)
MAX_DEFECT_ALIASES = (
    "max_defect_rate",
    "defect_rate_limit",
    "allowed_defect_rate",
    "defect_rate",
    "缺陷率上限",
    "允许缺陷率",
)
QUANTITY_ALIASES = (
    "quantity_kg",
    "order_kg",
    "lot_size_kg",
    "production_kg",
    "投产量kg",
    "需求数量kg",
    "批量kg",
)
PREFERENCE_ALIASES = (
    "preference",
    "priority",
    "preference_type",
    "偏好",
    "优先类型",
    "排序偏好",
)

RECIPE_META_KEYS = frozenset(
    norm_key(item)
    for item in (
        *RECIPE_ID_ALIASES,
        *MATERIAL_ID_ALIASES,
        *RATIO_ALIASES,
        *TEMP_ALIASES,
        *TEMP_MIN_ALIASES,
        *TEMP_MAX_ALIASES,
        *TRANSPARENCY_ALIASES,
        *LEAD_ALIASES,
        *ATMOSPHERE_ALIASES,
        *PIECE_MASS_ALIASES,
        *DEFECT_RATE_ALIASES,
        *COMPONENT_CONTAINER_ALIASES,
        "color_zone",
        "呈色分区",
        "ball_mill",
        "球磨参数",
        "glaze_application",
        "施釉参数",
        "notes",
        "备注",
    )
)


FILE_GROUPS = {
    "recipes": (
        "recipes",
        "recipe",
        "formulas",
        "historical_formulas",
        "history_formulas",
        "配方",
        "历史配方",
        "历史配方表",
    ),
    "samples": (
        "samples",
        "sample",
        "swatches",
        "color_samples",
        "colour_samples",
        "test_pieces",
        "试片",
        "呈色试片",
        "试片呈色记录",
    ),
    "materials": (
        "materials",
        "material",
        "raw_materials",
        "material_prices",
        "prices",
        "原料",
        "原料单价",
        "原料库存",
        "原料单价与库存",
    ),
    "demands": (
        "demands",
        "demand",
        "requirements",
        "selections",
        "selected_glaze_requirements",
        "选釉需求",
        "需求",
        "选择需求",
    ),
    "config": ("config", "settings", "options"),
}

TABLE_KEYS = {
    "recipes": ("recipes", "formulas", "配方", "历史配方"),
    "samples": ("samples", "swatches", "试片", "呈色试片"),
    "materials": ("materials", "raw_materials", "原料", "原料单价"),
    "demands": ("demands", "requirements", "选釉需求", "需求"),
    "config": ("config", "settings"),
}


def _open_text(path: Path):
    if path.suffix.lower() == ".gz":
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open("r", encoding="utf-8-sig", newline="")


def _decode_cell(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return ""
    if text[0] in "[{" or text.lower() in {"true", "false", "null"}:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return value
    return value


def _normalize_row(item: Mapping[str, Any]) -> dict[str, Any]:
    return {norm_key(key): _decode_cell(value) for key, value in item.items()}


def iter_rows(source: str | os.PathLike[str] | Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]:
    if not isinstance(source, (str, os.PathLike)):
        for row in source:
            yield _normalize_row(row)
        return
    path = Path(source).expanduser()
    suffix = path.suffix.lower()
    if suffix == ".gz":
        suffix = Path(path.stem).suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        with _open_text(path) as handle:
            for line_no, line in enumerate(handle, 1):
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise InputError(f"{path}:{line_no}: invalid JSONL: {exc.msg}") from exc
                if not isinstance(item, Mapping):
                    raise InputError(f"{path}:{line_no}: JSONL row must be an object")
                yield _normalize_row(item)
        return
    if suffix == ".json":
        with _open_text(path) as handle:
            try:
                payload = json.load(handle)
            except json.JSONDecodeError as exc:
                raise InputError(f"{path}: invalid JSON: {exc.msg}") from exc
        if isinstance(payload, Mapping):
            for key in ("rows", "data", "items", "records"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        if isinstance(payload, Mapping):
            payload = [payload]
        if not isinstance(payload, list):
            raise InputError(f"{path}: expected a JSON array or a rows/data/items field")
        for index, item in enumerate(payload):
            if not isinstance(item, Mapping):
                raise InputError(f"{path}: item {index} must be an object")
            yield _normalize_row(item)
        return
    if suffix not in {".csv", ".tsv", ".txt"}:
        raise InputError(f"{path}: unsupported table format; use CSV, TSV, JSON, or JSONL")
    with _open_text(path) as handle:
        sample = handle.read(65536)
        handle.seek(0)
        if suffix == ".tsv":
            dialect = csv.excel_tab
        else:
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            except csv.Error:
                dialect = csv.excel
        reader = csv.DictReader(handle, dialect=dialect)
        if not reader.fieldnames:
            raise InputError(f"{path}: CSV header is missing")
        for line_no, row in enumerate(reader, 2):
            if None in row:
                raise InputError(f"{path}:{line_no}: too many columns")
            yield {
                norm_key(key): _decode_cell(value)
                for key, value in row.items()
                if key is not None
            }


def _find_table_file(directory: Path, group: str) -> Path | None:
    names = tuple(norm_key(item) for item in FILE_GROUPS[group])
    candidates = sorted(
        path
        for path in directory.iterdir()
        if path.is_file()
        and (
            path.suffix.lower() in {".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".gz"}
        )
    )
    for path in candidates:
        base = norm_key(path.name)
        if any(base == name or base.startswith(name) or name in base for name in names):
            return path
    return None


def _load_manifest(path: Path) -> dict[str, Any]:
    with _open_text(path) as handle:
        try:
            payload = json.load(handle)
        except json.JSONDecodeError as exc:
            raise InputError(f"{path}: invalid JSON: {exc.msg}") from exc
    if not isinstance(payload, Mapping):
        raise InputError(f"{path}: manifest must be a JSON object")
    return dict(payload)


def _manifest_value(payload: Mapping[str, Any], group: str) -> Any:
    normalized = {norm_key(key): value for key, value in payload.items()}
    for key in TABLE_KEYS[group]:
        value = normalized.get(norm_key(key))
        if value is not None:
            return value
    return None


def discover_sources(
    input_path: str | os.PathLike[str],
    *,
    recipes_path: str | os.PathLike[str] | None = None,
    samples_path: str | os.PathLike[str] | None = None,
    materials_path: str | os.PathLike[str] | None = None,
    demands_path: str | os.PathLike[str] | None = None,
    config_path: str | os.PathLike[str] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    explicit = {
        "recipes": recipes_path,
        "samples": samples_path,
        "materials": materials_path,
        "demands": demands_path,
        "config": config_path,
    }
    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise InputError(f"input path does not exist: {path}")
    sources: dict[str, Any] = {}
    source_names: dict[str, str] = {}
    manifest: dict[str, Any] | None = None
    base_dir = path if path.is_dir() else path.parent
    if path.is_file() and path.suffix.lower() in {".json", ".jsonl"}:
        if path.suffix.lower() == ".json":
            possible = _load_manifest(path)
            if any(_manifest_value(possible, group) is not None for group in TABLE_KEYS):
                manifest = possible
    for group in TABLE_KEYS:
        value = explicit[group]
        if value is not None:
            candidate = Path(value).expanduser()
            if not candidate.is_absolute():
                candidate = base_dir / candidate
            sources[group] = candidate if candidate.is_file() else value
            source_names[group] = str(candidate)
            continue
        if manifest is not None:
            value = _manifest_value(manifest, group)
            if value is not None:
                if isinstance(value, str):
                    candidate = Path(value)
                    if not candidate.is_absolute():
                        candidate = base_dir / candidate
                    sources[group] = candidate
                    source_names[group] = str(candidate)
                else:
                    if isinstance(value, Mapping):
                        value = [value]
                    sources[group] = value
                    source_names[group] = f"{path}#{group}"
                continue
    search_dir = path if path.is_dir() else path.parent
    for group in TABLE_KEYS:
        if group in sources:
            continue
        found = _find_table_file(search_dir, group)
        if found is not None:
            sources[group] = found
            source_names[group] = str(found)
    for group in ("recipes", "samples", "materials", "demands"):
        if group not in sources:
            raise InputError(
                f"could not find {group} input; pass --{group[:-1]} or use a manifest"
            )
    if "config" in sources and not isinstance(sources["config"], (list, tuple)):
        config_path_value = Path(sources["config"])
        if config_path_value.is_file():
            with config_path_value.open("r", encoding="utf-8-sig") as handle:
                try:
                    sources["config"] = json.load(handle)
                except json.JSONDecodeError as exc:
                    raise InputError(f"{config_path_value}: invalid config JSON") from exc
    return sources, source_names


def load_materials(source: Any) -> tuple[dict[str, Material], list[str]]:
    materials: dict[str, Material] = {}
    order: list[str] = []
    for row_no, row in enumerate(iter_rows(source), 1):
        material_id = first(row, MATERIAL_ID_ALIASES)
        if material_id is None:
            material_id = first(row, ("name", "material_name", "oxide", "名称", "原料名称"))
        if material_id is None:
            material_id = f"material-{row_no}"
        material_id = str(material_id).strip()
        if not material_id:
            continue
        price = parse_price(first(row, MATERIAL_PRICE_ALIASES))
        stock = parse_stock_kg(first(row, STOCK_ALIASES))
        oxide = str(first(row, ("oxide", "component", "chemical_formula", "氧化物", "化学式"), "")).strip()
        name = str(first(row, ("name", "material_name", "名称", "原料名称"), "")).strip()
        aliases_value = first(row, ("aliases", "alias", "别名", "同义词"))
        if isinstance(aliases_value, (list, tuple)):
            alias_text = " ".join(str(item) for item in aliases_value)
        else:
            alias_text = str(aliases_value or "")
        lead = as_bool(first(row, LEAD_ALIASES, False))
        label = f"{material_id} {oxide} {name} {alias_text}".lower()
        if any(token in label for token in ("pbo", "lead", "铅", "氧化铅", "红丹", "密陀僧")):
            lead = True
        if material_id in materials:
            old = materials[material_id]
            price = old.unit_price if price is None else price
            stock = old.stock_kg if stock is None else stock
            lead = old.contains_lead or lead
            oxide = old.oxide or oxide
            name = old.name or name
        else:
            order.append(material_id)
        materials[material_id] = Material(
            material_id=material_id,
            unit_price=float("inf") if price is None else float(price),
            stock_kg=float("inf") if stock is None else float(stock),
            contains_lead=lead,
            oxide=oxide,
            name=name,
            raw=dict(row),
        )
    if not materials:
        raise InputError("material table is empty")
    return materials, order


def _build_material_lookup(materials: Mapping[str, Material]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for material_id, material in materials.items():
        values = [material_id, material.oxide, material.name]
        aliases = first(material.raw, ("aliases", "alias", "别名", "同义词"))
        if isinstance(aliases, (list, tuple)):
            values.extend(str(item) for item in aliases)
        elif aliases:
            values.extend(part for part in str(aliases).replace("|", ";").split(";"))
        for value in values:
            key = norm_key(value)
            if key and key not in lookup:
                lookup[key] = material_id
    return lookup


def _canonical_components(
    raw_components: Mapping[str, float],
    lookup: Mapping[str, str],
) -> dict[str, float]:
    result: dict[str, float] = {}
    for raw_key, amount in raw_components.items():
        key = _lookup_component(raw_key, lookup) or str(raw_key).strip()
        if not key or amount is None or not math.isfinite(float(amount)) or amount < 0:
            continue
        result[key] = result.get(key, 0.0) + float(amount)
    return result


def _lookup_component(key: Any, lookup: Mapping[str, str]) -> str | None:
    normalized = norm_key(key)
    if not normalized:
        return None
    candidates = [normalized]
    for prefix in ("原料", "组分", "成分", "含量", "质量分数"):
        if normalized.startswith(prefix) and len(normalized) > len(prefix):
            candidates.append(normalized[len(prefix) :])
    for suffix in (
        "质量分数",
        "重量分数",
        "摩尔分数",
        "massfraction",
        "molefraction",
        "molpct",
        "wtpct",
        "masspct",
        "percent",
        "pct",
        "wt",
        "含量",
        "配比",
        "比例",
    ):
        for candidate in tuple(candidates):
            if candidate.endswith(suffix) and len(candidate) > len(suffix):
                candidates.append(candidate[: -len(suffix)])
    for candidate in candidates:
        if candidate in lookup:
            return lookup[candidate]
    return None


def _looks_like_component(key: str, lookup: Mapping[str, str]) -> bool:
    normalized = norm_key(key)
    if not normalized:
        return False
    if _lookup_component(key, lookup) is not None:
        return True
    if normalized in RECIPE_META_KEYS:
        return False
    return bool(
        any(char.isdigit() for char in normalized)
        and any(token in normalized for token in ("o", "si", "al", "fe", "ca", "mg", "k", "na", "pb", "zn", "ti"))
    )


def _recipe_temperature(row: Mapping[str, Any]) -> tuple[float, float, float]:
    direct = first(row, TEMP_ALIASES)
    pair = parse_number_pair(direct)
    if pair is not None:
        low, high = pair
    else:
        low = as_float(first(row, TEMP_MIN_ALIASES))
        high = as_float(first(row, TEMP_MAX_ALIASES))
        if low is None and high is None:
            return float("nan"), float("nan"), float("nan")
        low = high if low is None else low
        high = low if high is None else high
    if low > high:
        low, high = high, low
    return (low + high) / 2.0, float(low), float(high)


def _is_long_recipe_format(row: Mapping[str, Any]) -> bool:
    return first(row, MATERIAL_ID_ALIASES) is not None and first(row, RATIO_ALIASES) is not None


def load_recipes(
    source: Any,
    materials: Mapping[str, Material],
    *,
    default_piece_mass_kg: float = 1.0,
) -> tuple[RecipeTable, int]:
    lookup = _build_material_lookup(materials)
    iterator = iter(iter_rows(source))
    try:
        first_row = next(iterator)
    except StopIteration:
        raise InputError("recipe table is empty") from None
    rows = itertools.chain((first_row,), iterator)
    long_format = _is_long_recipe_format(first_row)
    recipe_ids: list[str] = []
    components: dict[str, dict[str, float]] = {}
    temps: list[float] = []
    trans: list[float] = []
    lead: list[bool] = []
    piece_mass: list[float] = []
    defect: list[float] = []
    atmosphere: list[str] = []
    index: dict[str, int] = {}
    component_rows = 0

    def add_recipe(row: Mapping[str, Any]) -> str | None:
        rid = first(row, RECIPE_ID_ALIASES)
        if rid is None or str(rid).strip() == "":
            return None
        recipe_id = str(rid).strip()
        if recipe_id in index:
            return recipe_id
        temp, _, _ = _recipe_temperature(row)
        tr = parse_transparency(first(row, TRANSPARENCY_ALIASES))
        mass = as_float(first(row, PIECE_MASS_ALIASES), default_piece_mass_kg)
        dr = as_float(first(row, DEFECT_RATE_ALIASES))
        if dr is not None and dr > 1.0:
            dr /= 100.0
        index[recipe_id] = len(recipe_ids)
        recipe_ids.append(recipe_id)
        components[recipe_id] = {}
        temps.append(temp)
        trans.append(float("nan") if tr is None else float(tr))
        lead.append(as_bool(first(row, LEAD_ALIASES, False)))
        piece_mass.append(default_piece_mass_kg if mass is None or mass <= 0 else float(mass))
        defect.append(float("nan") if dr is None else float(dr))
        atmosphere.append(str(first(row, ATMOSPHERE_ALIASES, "")).strip())
        return recipe_id

    if long_format:
        for row_no, row in enumerate(rows, 1):
            rid = add_recipe(row)
            if rid is None:
                continue
            component = first(row, MATERIAL_ID_ALIASES)
            amount = as_float(first(row, RATIO_ALIASES))
            if component is None or amount is None:
                continue
            key = lookup.get(norm_key(component), str(component).strip())
            components[rid][key] = components[rid].get(key, 0.0) + float(amount)
            component_rows += 1
    else:
        for row_no, row in enumerate(rows, 1):
            rid = add_recipe(row)
            if rid is None:
                continue
            raw_components: dict[str, float] = {}
            found_container = False
            for alias in COMPONENT_CONTAINER_ALIASES:
                value = first(row, (alias,))
                if value not in (None, ""):
                    parsed = parse_mapping(value)
                    if parsed:
                        raw_components.update(parsed)
                        found_container = True
            if not found_container:
                for key, value in row.items():
                    if _looks_like_component(key, lookup):
                        number = as_float(value)
                        if number is not None:
                            raw_components[str(key)] = number
            components[rid].update(_canonical_components(raw_components, lookup))
            if raw_components:
                component_rows += len(raw_components)

    if not recipe_ids:
        raise InputError("recipe table has no valid recipe_id rows")
    return (
        RecipeTable(
            recipe_ids=recipe_ids,
            components=components,
            firing_temps=np.asarray(temps, dtype=np.float32),
            transparency=np.asarray(trans, dtype=np.float32),
            contains_lead=np.asarray(lead, dtype=np.bool_),
            piece_mass_kg=np.asarray(piece_mass, dtype=np.float32),
            explicit_defect_rate=np.asarray(defect, dtype=np.float32),
            atmosphere=atmosphere,
            index=index,
        ),
        component_rows,
    )


def compute_recipe_metrics(
    recipes: RecipeTable,
    materials: Mapping[str, Material],
) -> RecipeMetrics:
    count = recipes.count
    unit_cost = np.full(count, np.inf, dtype=np.float64)
    stock_ok = np.zeros(count, dtype=np.bool_)
    stock_coverage = np.zeros(count, dtype=np.float32)
    component_cost = np.zeros(count, dtype=np.float64)
    nonzero = np.zeros(count, dtype=np.int16)
    for i, recipe_id in enumerate(recipes.recipe_ids):
        mapping = recipes.components.get(recipe_id, {})
        total = sum(mapping.values())
        if total <= 0 or not mapping:
            continue
        cost = 0.0
        coverage = float("inf")
        valid = True
        piece_mass = float(recipes.piece_mass_kg[i])
        for component, ratio in mapping.items():
            material = materials.get(component)
            if material is None:
                valid = False
                continue
            fraction = ratio / total
            required = fraction * piece_mass
            if material.contains_lead:
                recipes.contains_lead[i] = True
            if not math.isfinite(material.unit_price):
                valid = False
            else:
                cost += fraction * material.unit_price
            if required > 0:
                coverage = min(coverage, material.stock_kg / required)
            elif material.stock_kg <= 0:
                coverage = 0.0
        if valid:
            unit_cost[i] = cost * piece_mass
            component_cost[i] = cost
            nonzero[i] = len(mapping)
            stock_coverage[i] = coverage if math.isfinite(coverage) else 1.0e9
            stock_ok[i] = coverage >= 1.0 - 1e-9
    return RecipeMetrics(
        unit_cost=unit_cost,
        stock_ok=stock_ok,
        stock_coverage=stock_coverage,
        component_cost=component_cost,
        nonzero_components=nonzero,
    )


def _sample_defect(row: Mapping[str, Any]) -> bool:
    for alias in (
        "crazing",
        "crack",
        "cracked",
        "ice_crack",
        "冰裂",
        "开裂",
        "裂纹",
        "pinhole",
        "pin_hole",
        "针孔",
        "defect",
        "defective",
        "缺陷",
    ):
        value = first(row, (alias,))
        if value is not None and as_bool(value):
            return True
    rate = as_float(first(row, DEFECT_RATE_ALIASES))
    return rate is not None and rate > 0


def load_samples(
    source: Any,
    recipes: RecipeTable,
) -> ColorAggregate:
    recipe_ids = recipes.index
    batch_index: dict[str, int] = {}
    batch_ids: list[str] = []
    sample_ids: list[str] = []
    recipe_idx = array("i")
    batch_idx = array("i")
    lightness = array("f")
    a_values = array("f")
    b_values = array("f")
    transparency = array("f")
    defects = array("b")
    for row_no, row in enumerate(iter_rows(source), 1):
        rid = first(row, RECIPE_ID_ALIASES)
        if rid is None:
            rid = first(row, ("recipe", "formula", "配方"))
        if rid is None:
            continue
        recipe_id = str(rid).strip()
        r_idx = recipe_ids.get(recipe_id)
        if r_idx is None:
            continue
        sid = first(row, SAMPLE_ID_ALIASES)
        sample_id = str(sid).strip() if sid is not None else f"sample-{row_no}"
        bid = first(row, BATCH_ID_ALIASES)
        batch_id = str(bid).strip() if bid is not None else "__default__"
        b_idx = batch_index.get(batch_id)
        if b_idx is None:
            b_idx = len(batch_ids)
            batch_index[batch_id] = b_idx
            batch_ids.append(batch_id)
        l_value, a_value, b_value = parse_color(row)
        t_value = parse_transparency(first(row, TRANSPARENCY_ALIASES))
        sample_ids.append(sample_id)
        recipe_idx.append(r_idx)
        batch_idx.append(b_idx)
        lightness.append(float(l_value))
        a_values.append(float(a_value))
        b_values.append(float(b_value))
        transparency.append(float("nan") if t_value is None else float(t_value))
        defects.append(1 if _sample_defect(row) else 0)
    if not sample_ids:
        raise InputError("sample table has no rows matching known recipe_id values")
    lab = np.column_stack(
        (
            np.frombuffer(lightness, dtype=np.float32),
            np.frombuffer(a_values, dtype=np.float32),
            np.frombuffer(b_values, dtype=np.float32),
        )
    )
    sample_recipe_idx = np.frombuffer(recipe_idx, dtype=np.int32).copy()
    sample_batch_idx = np.frombuffer(batch_idx, dtype=np.int32).copy()
    trans = np.frombuffer(transparency, dtype=np.float32).copy()
    defect_flags = np.frombuffer(defects, dtype=np.int8).copy()
    return aggregate_samples(
        recipes=recipes,
        sample_ids=sample_ids,
        sample_recipe_idx=sample_recipe_idx,
        sample_batch_idx=sample_batch_idx,
        batch_ids=batch_ids,
        lab=lab,
        transparency=trans,
        defect_flags=defect_flags,
    )


def aggregate_samples(
    *,
    recipes: RecipeTable,
    sample_ids: list[str],
    sample_recipe_idx: np.ndarray,
    sample_batch_idx: np.ndarray,
    batch_ids: list[str],
    lab: np.ndarray,
    transparency: np.ndarray,
    defect_flags: np.ndarray,
) -> ColorAggregate:
    n_recipes = recipes.count
    n_samples = len(sample_ids)
    center_l = np.full(n_recipes, np.nan, dtype=np.float32)
    center_a = np.full(n_recipes, np.nan, dtype=np.float32)
    center_b = np.full(n_recipes, np.nan, dtype=np.float32)
    valid = np.all(np.isfinite(lab), axis=1)
    valid_idx = np.flatnonzero(valid)
    evidence = np.full((n_recipes, 12), -1, dtype=np.int32)
    evidence_count = np.zeros(n_recipes, dtype=np.uint8)
    if valid_idx.size:
        valid_recipes = sample_recipe_idx[valid_idx].astype(np.int64, copy=False)
        valid_batches = sample_batch_idx[valid_idx].astype(np.int64, copy=False)
        n_batches = max(len(batch_ids), 1)
        pair_key = valid_recipes * n_batches + valid_batches
        _, inverse = np.unique(pair_key, return_inverse=True)
        group_count = int(inverse.max()) + 1
        group_counts = np.bincount(inverse, minlength=group_count).astype(np.float64)
        group_lab = np.column_stack(
            [
                np.bincount(
                    inverse,
                    weights=lab[valid_idx, column].astype(np.float64),
                    minlength=group_count,
                )
                / group_counts
                for column in range(3)
            ]
        )
        group_recipe = np.zeros(group_count, dtype=np.int64)
        group_recipe[inverse] = valid_recipes
        recipe_counts = np.bincount(group_recipe, minlength=n_recipes).astype(np.float64)
        for column, target in enumerate((center_l, center_a, center_b)):
            values = np.bincount(
                group_recipe,
                weights=group_lab[:, column],
                minlength=n_recipes,
            )
            target[:] = np.divide(
                values,
                recipe_counts,
                out=np.full(n_recipes, np.nan, dtype=np.float64),
                where=recipe_counts > 0,
            )

        center = np.column_stack((center_l, center_a, center_b))
        distances = np.linalg.norm(
            lab[valid_idx].astype(np.float64) - center[valid_recipes],
            axis=1,
        )
        order = np.lexsort((distances, valid_recipes))
        sorted_idx = valid_idx[order]
        sorted_recipes = valid_recipes[order]
        change = np.flatnonzero(sorted_recipes[1:] != sorted_recipes[:-1]) + 1
        starts = np.concatenate(([0], change))
        counts = np.diff(np.concatenate((starts, [sorted_idx.size])))
        within_rank = np.arange(sorted_idx.size) - np.repeat(starts, counts)
        take = within_rank < 12
        take_recipes = sorted_recipes[take]
        take_ranks = within_rank[take]
        evidence[take_recipes, take_ranks] = sorted_idx[take]
        evidence_count[take_recipes] = np.maximum(
            evidence_count[take_recipes], (take_ranks + 1).astype(np.uint8)
        )

    sample_counts = np.bincount(
        sample_recipe_idx, minlength=n_recipes
    ).astype(np.float64)
    defect_counts = np.bincount(
        sample_recipe_idx, weights=defect_flags.astype(np.float64), minlength=n_recipes
    )
    defect_rate = np.divide(
        defect_counts,
        sample_counts,
        out=np.full(n_recipes, np.nan, dtype=np.float64),
        where=sample_counts > 0,
    ).astype(np.float32)
    trans_sum = np.bincount(
        sample_recipe_idx,
        weights=np.nan_to_num(transparency, nan=0.0).astype(np.float64),
        minlength=n_recipes,
    )
    trans_count = np.bincount(
        sample_recipe_idx,
        weights=np.isfinite(transparency).astype(np.float64),
        minlength=n_recipes,
    )
    trans_mean = np.divide(
        trans_sum,
        trans_count,
        out=np.full(n_recipes, np.nan, dtype=np.float64),
        where=trans_count > 0,
    ).astype(np.float32)
    combined_trans = np.where(
        np.isfinite(recipes.transparency),
        recipes.transparency,
        trans_mean,
    ).astype(np.float32)
    return ColorAggregate(
        lightness=center_l,
        a=center_a,
        b=center_b,
        valid=np.isfinite(center_l) & np.isfinite(center_a) & np.isfinite(center_b),
        defect_rate=defect_rate,
        transparency=combined_trans,
        evidence_sample_idx=evidence,
        evidence_count=evidence_count,
        sample_ids=sample_ids,
        sample_recipe_idx=sample_recipe_idx,
        sample_batch_idx=sample_batch_idx,
        batch_ids=batch_ids,
        sample_lab=lab,
    )


def parse_preference(value: Any, demand_id: str) -> str:
    text = norm_key(value)
    if any(token in text for token in ("cost", "成本", "价格", "低价", "便宜")):
        return "cost"
    if any(token in text for token in ("hue", "color", "colour", "色相", "色差", "颜色")):
        return "hue"
    return "hue" if sum(ord(char) for char in demand_id) % 2 == 0 else "cost"


def load_demands(source: Any) -> list[Demand]:
    demands: list[Demand] = []
    for row_no, row in enumerate(iter_rows(source), 1):
        did = first(row, DEMAND_ID_ALIASES)
        demand_id = str(did).strip() if did is not None else f"demand-{row_no:05d}"
        l_value, a_value, b_value = parse_color(row, prefix="target_")
        if not math.isfinite(l_value):
            l_value, a_value, b_value = parse_color(row)
        if not math.isfinite(l_value):
            wanted = parse_mapping(
                first(row, ("target_color", "目标色", "目标色相", "target_lab", "lab"))
            )
            if wanted:
                l_value = as_float(first(wanted, ("l", "lightness", "明度")))
                a_value = as_float(first(wanted, ("a",)))
                b_value = as_float(first(wanted, ("b",)))
        temp_min = as_float(first(row, DEMAND_TEMP_MIN_ALIASES))
        temp_max = as_float(first(row, DEMAND_TEMP_MAX_ALIASES))
        temp_pair = parse_number_pair(
            first(
                row,
                (
                    "temperature_band",
                    "temp_band",
                    "temperature_range",
                    "temp_range",
                    "温度带",
                    "温度范围",
                ),
            )
        )
        if temp_pair is not None:
            temp_min = temp_pair[0] if temp_min is None else temp_min
            temp_max = temp_pair[1] if temp_max is None else temp_max
        direct_temp = first(row, TEMP_ALIASES)
        if temp_min is None and temp_max is None and direct_temp is not None:
            pair = parse_number_pair(direct_temp)
            if pair is not None:
                temp_min, temp_max = pair
        trans = parse_transparency(first(row, TRANSPARENCY_REQ_ALIASES))
        max_defect = as_float(first(row, MAX_DEFECT_ALIASES))
        if max_defect is not None and max_defect > 1.0:
            max_defect /= 100.0
        allowance = as_float(first(row, DELTA_E_ALIASES))
        cost_cap = as_float(first(row, COST_CAP_ALIASES))
        preference = parse_preference(first(row, PREFERENCE_ALIASES), demand_id)
        demand = Demand(
            demand_id=demand_id,
            preference=preference,
            target_l=float("nan") if l_value is None else float(l_value),
            target_a=float("nan") if a_value is None else float(a_value),
            target_b=float("nan") if b_value is None else float(b_value),
            allowed_delta_e=allowance,
            cost_cap=cost_cap,
            temp_min=temp_min,
            temp_max=temp_max,
            transparency_requirement=trans,
            allow_lead=as_bool(first(row, ALLOW_LEAD_ALIASES, False)),
            max_defect_rate=max_defect,
            quantity_kg=max(0.0, as_float(first(row, QUANTITY_ALIASES), 1.0) or 1.0),
            raw=dict(row),
        )
        demands.append(demand)
    if not demands:
        raise InputError("demand table is empty")
    return demands


def load_batch(
    input_path: str | os.PathLike[str],
    *,
    recipes_path: str | os.PathLike[str] | None = None,
    samples_path: str | os.PathLike[str] | None = None,
    materials_path: str | os.PathLike[str] | None = None,
    demands_path: str | os.PathLike[str] | None = None,
    config_path: str | os.PathLike[str] | None = None,
) -> BatchData:
    sources, source_names = discover_sources(
        input_path,
        recipes_path=recipes_path,
        samples_path=samples_path,
        materials_path=materials_path,
        demands_path=demands_path,
        config_path=config_path,
    )
    config = sources.get("config") or {}
    if not isinstance(config, Mapping):
        config = {}
    else:
        config = {norm_key(key): value for key, value in config.items()}
    default_piece_mass = as_float(
        first(config, ("default_piece_mass_kg", "piece_mass_kg", "单件质量kg")),
        1.0,
    )
    materials, material_order = load_materials(sources["materials"])
    recipes, component_rows = load_recipes(
        sources["recipes"],
        materials,
        default_piece_mass_kg=default_piece_mass or 1.0,
    )
    metrics = compute_recipe_metrics(recipes, materials)
    # Component ratios have been folded into unit cost, lead and stock coverage.
    # Release the sparse nested dictionaries before the much larger sample table
    # is read; they are not needed by ranking or output.
    recipes.components = {}
    colors = load_samples(sources["samples"], recipes)
    demands = load_demands(sources["demands"])
    return BatchData(
        materials=materials,
        material_order=material_order,
        recipes=recipes,
        metrics=metrics,
        colors=colors,
        demands=demands,
        component_rows=component_rows,
        source_files=source_names,
    )
