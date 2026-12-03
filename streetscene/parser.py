"""Rule-based Chinese interview parser with explicit interval-conflict retention."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .determinism import select_variant, stable_digest
from .errors import ParseError
from .models import Conflict, Element, Interval, Observation, Street


NUM_TOKEN = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百]+|半)"
SEP_TOKEN = r"(?:到|至|—|–|~|～|－|-)"

_RANGE_RE = re.compile(
    rf"(?P<a>{NUM_TOKEN})\s*(?:(?P<sep>{SEP_TOKEN})\s*(?P<b>{NUM_TOKEN}))?"
)

_DIRECTION_RE = re.compile(r"(东西|南北|西东|北南)(?:方向|走向|向)")
_DIRECTION_SHORT_RE = re.compile(r"(东西|南北)(?:向)")

_MATERIAL_PATTERNS: tuple[tuple[str, str], ...] = (
    ("彩色透水砖", "permeable_brick"),
    ("透水砖", "permeable_brick"),
    ("红砖", "brick"),
    ("青砖", "grey_brick"),
    ("灰砖", "grey_brick"),
    ("面砖", "brick"),
    ("砖", "brick"),
    ("清水混凝土", "concrete"),
    ("混凝土", "concrete"),
    ("石材", "stone"),
    ("青石", "stone"),
    ("木头", "wood"),
    ("木材", "wood"),
    ("木质", "wood"),
    ("玻璃", "glass"),
    ("金属", "metal"),
    ("钢材", "metal"),
    ("涂料", "plaster"),
    ("沥青", "asphalt"),
    ("水泥", "concrete"),
    ("草地", "soil"),
    ("绿地", "soil"),
    ("土壤", "soil"),
)

_FEATURE_PATTERNS: tuple[str, ...] = (
    "骑楼",
    "坡屋顶",
    "平屋顶",
    "雨棚",
    "外挑",
    "晒台",
    "连廊",
)

_SIDE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("东北侧", "northeast"),
    ("西北侧", "northwest"),
    ("东南侧", "southeast"),
    ("西南侧", "southwest"),
    ("东侧", "east"),
    ("西侧", "west"),
    ("南侧", "south"),
    ("北侧", "north"),
    ("街东", "east"),
    ("街西", "west"),
    ("街南", "south"),
    ("街北", "north"),
    ("东面", "east"),
    ("西面", "west"),
    ("南面", "south"),
    ("北面", "north"),
    ("北口", "north_end"),
    ("南口", "south_end"),
    ("东口", "east_end"),
    ("西口", "west_end"),
    ("西端", "west_end"),
    ("东端", "east_end"),
    ("北端", "north_end"),
    ("南端", "south_end"),
    ("尽头", "tail_end"),
    ("末端", "tail_end"),
)

_BUILDING_WORDS = (
    "楼",
    "建筑",
    "商铺",
    "店面",
    "店屋",
    "骑楼",
    "砖房",
    "住宅",
    "厂房",
)
_OPEN_WORDS = (
    "空地",
    "广场",
    "口袋公园",
    "院子",
    "天井",
    "绿地",
    "草坪",
    "晒太阳",
    "休憩",
)
_STREET_WORDS = ("街道", "街巷", "巷子", "巷道", "路口", "北口", "南口", "东口", "西口", "收窄")


@dataclass
class ParseResult:
    sample_id: str
    source_path: str
    street: Street
    elements: list[Element]
    conflicts: list[Conflict]
    ambiguities: list[dict[str, Any]]
    entries: list[dict[str, Any]]
    warnings: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        axis = self.street.effective.get("axis", self.street.axis)
        element_dicts = []
        for element in self.elements:
            item = element.to_dict()
            item["street_axis"] = axis
            item["street_axis_label"] = self.street.effective.get(
                "axis_label", self.street.axis_label
            )
            element_dicts.append(item)
        return {
            "schema_version": "1.0",
            "sample_id": self.sample_id,
            "source_path": self.source_path,
            "coordinate_rule": (
                "沿街坐标 s 沿街道轴向增加，横向坐标 t 以正方向表示北/东侧（"
                "EW 街道正 t 为北，NS 街道正 t 为东）；世界坐标 x 向东、y 向上、z 向北。"
            ),
            "street": self.street.to_dict(),
            "elements": element_dicts,
            "conflicts": [conflict.to_dict() for conflict in self.conflicts],
            "ambiguities": list(self.ambiguities),
            "entries": list(self.entries),
            "warnings": list(self.warnings),
            "stats": {
                "element_count": len(self.elements),
                "building_count": sum(1 for element in self.elements if element.kind == "building"),
                "open_space_count": sum(1 for element in self.elements if element.kind == "open_space"),
                "conflict_count": len(self.conflicts),
                "ambiguity_count": len(self.ambiguities),
                "entry_count": len(self.entries),
            },
        }


def parse_file(path: str | Path, seed: int) -> ParseResult:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError("E_TEXT_ENCODING", f"访谈文本不是 UTF-8 编码：{exc}") from exc
    except OSError as exc:
        raise ParseError("E_READ_FAILED", f"无法读取访谈文本：{exc}") from exc
    return parse_text(text, source_path=str(path), seed=seed, default_sample_id=path.stem)


def parse_text(
    text: str,
    *,
    source_path: str,
    seed: int,
    default_sample_id: str,
) -> ParseResult:
    sample_id = default_sample_id
    elements: dict[str, Element] = {}
    street = Street(street_id="STREET-001", axis="EW", axis_label="东西向")
    direction_observations: list[Observation] = []
    entries: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    entry_counter = 0
    inferred_building_counter = 0
    inferred_open_counter = 0

    raw_lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    for line_no, raw_line in enumerate(raw_lines, start=1):
        line = _strip_bullet(raw_line)
        if not line or line.startswith("#"):
            continue

        id_match = re.match(r"^(?:访谈编号|样本编号|编号)\s*[:：]\s*(\S+)", line)
        if id_match:
            sample_id = id_match.group(1)
            continue

        direction_meta = re.match(r"^街道(?:走向|方向)\s*[:：]\s*(\S+)", line)
        if direction_meta:
            axis_info = _axis_from_label(direction_meta.group(1))
            if axis_info:
                entry_id = f"META{line_no:03d}"
                observation = Observation(
                    entry_id=entry_id,
                    fragment_id=f"{entry_id}:axis",
                    text=line,
                    value=axis_info,
                )
                direction_observations.append(observation)
                _append_street_source(street, observation)
            else:
                warnings.append({"line": line_no, "code": "E_UNKNOWN_DIRECTION", "text": line})
            entries.append(
                {
                    "entry_id": f"META{line_no:03d}",
                    "line": line_no,
                    "text": line,
                    "kind": "metadata_direction",
                }
            )
            continue

        if _is_metadata_only(line):
            continue

        entry_counter += 1
        entry_id = _extract_entry_id(line, entry_counter)
        explicit_ids = _extract_element_ids(line)
        direction_values = _direction_values(line)
        if direction_values:
            for axis_info in direction_values:
                observation = Observation(
                    entry_id=entry_id,
                    fragment_id=f"{entry_id}:axis",
                    text=line,
                    value=axis_info,
                )
                direction_observations.append(observation)
                _append_street_source(street, observation)

        kinds = _text_kinds(line)
        has_street_signals = _has_street_signal(line)
        if not explicit_ids and not kinds and not has_street_signals:
            if direction_values:
                entries.append(
                    {
                        "entry_id": entry_id,
                        "line": line_no,
                        "text": line,
                        "kind": "direction_statement",
                    }
                )
                continue
            warnings.append({"line": line_no, "code": "W_UNCLASSIFIED_LINE", "text": line})
            continue

        ids_to_create = explicit_ids[:]
        if (
            not ids_to_create
            and _refers_to_prior(line)
            and any(kind in kinds for kind in ("building", "open_space"))
        ):
            prior_id = _prior_element_id(elements, kinds)
            if prior_id is not None:
                ids_to_create = [prior_id]
        if not ids_to_create and has_street_signals and not any(kind in ("building", "open_space") for kind in kinds):
            ids_to_create = [street.street_id]
        if not ids_to_create:
            if "open_space" in kinds:
                inferred_open_counter += 1
                ids_to_create = [f"O{inferred_open_counter:03d}"]
            elif "building" in kinds:
                inferred_building_counter += 1
                ids_to_create = [f"B{inferred_building_counter:03d}"]
            elif has_street_signals:
                ids_to_create = [street.street_id]

        parsed_quantities = _extract_quantities(line)
        material_names = _extract_materials(line)
        features = [feature for feature in _FEATURE_PATTERNS if feature in line]
        side = _extract_side(line)
        entry_record = {
            "entry_id": entry_id,
            "line": line_no,
            "text": line,
            "kind": "description",
            "element_ids": list(ids_to_create),
            "quantities": {key: interval.to_dict() for key, interval in parsed_quantities.items()},
            "materials": material_names,
            "side": side,
        }
        entries.append(entry_record)

        if not ids_to_create:
            warnings.append({"line": line_no, "code": "W_NO_ELEMENT_ID", "text": line})
            continue

        for element_id in ids_to_create:
            if element_id == street.street_id or element_id.upper().startswith(("STREET", "ST-")):
                _add_observations(
                    street,
                    entry_id=entry_id,
                    line=line,
                    parsed_quantities=parsed_quantities,
                    street_line=True,
                )
                continue

            existing = elements.get(element_id)
            kind = _kind_for_id(element_id, kinds, existing.kind if existing else None)
            if existing is None:
                element = Element(
                    element_id=element_id,
                    kind=kind,
                    street_id=street.street_id,
                    side=side or "unspecified",
                )
                elements[element_id] = element
            else:
                element = existing
                if side and element.side == "unspecified":
                    element.side = side
            _add_observations(
                element,
                entry_id=entry_id,
                line=line,
                parsed_quantities=parsed_quantities,
                street_line=False,
            )
            for material in material_names:
                if material not in element.materials:
                    element.materials.append(material)
            for feature in features:
                if feature not in element.features:
                    element.features.append(feature)
            if not material_names and element.kind in ("building", "open_space"):
                element.material_missing = True

    if not elements and not direction_observations:
        raise ParseError("E_NO_DESCRIPTIONS", "访谈文本中没有可识别的空间描述或街道走向")

    ambiguities: list[dict[str, Any]] = []
    conflicts: list[Conflict] = []

    for element in sorted(elements.values(), key=lambda item: item.element_id):
        _resolve_element(element, seed=seed, conflicts=conflicts, ambiguities=ambiguities)

    _resolve_street(
        street,
        direction_observations=direction_observations,
        seed=seed,
        conflicts=conflicts,
        ambiguities=ambiguities,
    )

    _assign_conflict_ids(conflicts, ambiguities)
    _attach_conflict_ids(elements, street, conflicts, ambiguities)
    _finalize_materials(list(elements.values()))

    return ParseResult(
        sample_id=sample_id,
        source_path=source_path,
        street=street,
        elements=sorted(elements.values(), key=lambda item: item.element_id),
        conflicts=conflicts,
        ambiguities=ambiguities,
        entries=entries,
        warnings=warnings,
    )


def _append_street_source(street: Street, observation: Observation) -> None:
    if not any(item["fragment_id"] == observation.fragment_id for item in street.source_fragments):
        street.source_fragments.append(
            {
                "fragment_id": observation.fragment_id,
                "entry_id": observation.entry_id,
                "text": observation.text,
            }
        )


def _add_observations(
    target: Element | Street,
    *,
    entry_id: str,
    line: str,
    parsed_quantities: dict[str, Interval],
    street_line: bool,
) -> None:
    if not parsed_quantities:
        fragment_id = f"{entry_id}:text"
        if isinstance(target, Street):
            if not any(item["fragment_id"] == fragment_id for item in target.source_fragments):
                target.source_fragments.append(
                    {
                        "fragment_id": fragment_id,
                        "entry_id": entry_id,
                        "text": line,
                    }
                )
        elif not any(item["fragment_id"] == fragment_id for item in target.source_fragments):
            target.source_fragments.append(
                {
                    "fragment_id": fragment_id,
                    "entry_id": entry_id,
                    "text": line,
                }
            )
        return
    for parameter, interval in parsed_quantities.items():
        observation = Observation(
            entry_id=entry_id,
            fragment_id=f"{entry_id}:{parameter}",
            text=line,
            value=interval,
        )
        target.add_observation(parameter, observation)
        if isinstance(target, Street):
            _append_street_source(target, observation)


def _resolve_element(
    element: Element,
    *,
    seed: int,
    conflicts: list[Conflict],
    ambiguities: list[dict[str, Any]],
) -> None:
    for parameter, observations in sorted(element.observations.items()):
        intervals = [Interval.from_value(observation.value) for observation in observations]
        if not intervals:
            continue
        separate = _has_disjoint_pair(intervals)
        if separate:
            variants = []
            for index, observation in enumerate(observations):
                variants.append(
                    {
                        "variant_id": chr(ord("A") + index),
                        "entry_id": observation.entry_id,
                        "fragment_id": observation.fragment_id,
                        "text": observation.text,
                        "value": Interval.from_value(observation.value).to_dict(),
                    }
                )
            selected_index = select_variant(
                seed,
                (element.element_id, parameter),
                list(range(len(variants))),
            )
            selected_interval = Interval.from_value(observations[selected_index].value)
            conflict = Conflict(
                conflict_id="",
                element_id=element.element_id,
                parameter=parameter,
                variants=variants,
                selected_variant_id=variants[selected_index]["variant_id"],
                selected_value=selected_interval.to_dict(),
                selected_interval=selected_interval,
                kind="interval_disjoint",
                explanation=(
                    "来源条目给出的区间互不重叠；保留所有取值，并按固定随机种子选择一侧。"
                    "报告中的 selected_interval 是实际进入场景采样的来源区间。"
                ),
            )
            conflicts.append(conflict)
            element.effective[parameter] = selected_interval
            element.conflict_ids.append(conflict.conflict_id)
            element.selection_records[parameter] = {
                "source": "conflict_variant",
                "conflict_id": conflict.conflict_id,
                "selected_variant_id": conflict.selected_variant_id,
                "selected_interval": selected_interval.to_dict(),
                "decision_digest": stable_digest(seed, element.element_id, parameter, "conflict"),
            }
        else:
            low = min(interval.min for interval in intervals)
            high = max(interval.max for interval in intervals)
            unit = intervals[0].unit
            interval = Interval(low, high, unit)
            element.effective[parameter] = interval
            element.selection_records[parameter] = {
                "source": "merged_compatible_observations",
                "observation_fragment_ids": [observation.fragment_id for observation in observations],
                "merged_interval": interval.to_dict(),
            }

    if element.kind in ("building", "open_space"):
        missing_materials = not element.materials
        if missing_materials:
            element.material_missing = True
            ambiguity = {
                "ambiguity_id": "",
                "element_id": element.element_id,
                "kind": "material_missing",
                "detail": "来源描述未给出可识别的材质类别；场景使用 unknown 调色板占位，不推断具体材质。",
                "fragment_ids": [
                    fragment["fragment_id"] for fragment in element.source_fragments
                ],
            }
            ambiguities.append(ambiguity)


def _resolve_street(
    street: Street,
    *,
    direction_observations: list[Observation],
    seed: int,
    conflicts: list[Conflict],
    ambiguities: list[dict[str, Any]],
) -> None:
    distinct_axes: list[dict[str, str]] = []
    for observation in direction_observations:
        value = observation.value
        if isinstance(value, dict) and value.get("axis") not in {item["axis"] for item in distinct_axes}:
            distinct_axes.append({"axis": str(value["axis"]), "axis_label": str(value["axis_label"])})

    if distinct_axes:
        street.observations["axis"] = list(direction_observations)
        selected_index = select_variant(seed, (street.street_id, "axis"), distinct_axes)
        selected = distinct_axes[selected_index]
        if len(distinct_axes) > 1:
            variants = []
            for index, axis_info in enumerate(distinct_axes):
                source = next(
                    (
                        observation
                        for observation in direction_observations
                        if isinstance(observation.value, dict)
                        and observation.value.get("axis") == axis_info["axis"]
                    ),
                    None,
                )
                variants.append(
                    {
                        "variant_id": chr(ord("A") + index),
                        "entry_id": source.entry_id if source else "UNKNOWN",
                        "fragment_id": source.fragment_id if source else f"axis:{index}",
                        "text": source.text if source else "",
                        "value": axis_info,
                    }
                )
            conflict = Conflict(
                conflict_id="",
                element_id=street.street_id,
                parameter="axis",
                variants=variants,
                selected_variant_id=chr(ord("A") + selected_index),
                selected_value=selected,
                kind="street_direction_conflict",
                explanation=(
                    "街道走向先后矛盾；两种走向均保留，场景按固定随机种子选择一侧轴向。"
                ),
            )
            conflicts.append(conflict)
            street.conflict_ids.append(conflict.conflict_id)
            street.selection_records["axis"] = {
                "source": "conflict_variant",
                "conflict_id": conflict.conflict_id,
                "selected_variant_id": conflict.selected_variant_id,
                "selected_axis": selected,
                "decision_digest": stable_digest(seed, street.street_id, "axis", "conflict"),
            }
        else:
            street.selection_records["axis"] = {
                "source": "single_direction_observation",
                "selected_axis": selected,
            }
        street.axis = selected["axis"]
        street.axis_label = selected["axis_label"]
        street.effective["axis"] = selected["axis"]
        street.effective["axis_label"] = selected["axis_label"]
    else:
        street.effective["axis"] = "EW"
        street.effective["axis_label"] = "东西向"
        street.selection_records["axis"] = {
            "source": "default_no_observation",
            "selected_axis": {"axis": "EW", "axis_label": "东西向"},
        }
        ambiguities.append(
            {
                "ambiguity_id": "",
                "element_id": street.street_id,
                "kind": "street_direction_missing",
                "detail": "未找到街道走向说明，默认采用东西向；该默认不是居民原话，需在讨论中确认。",
                "fragment_ids": [],
            }
        )

    width_observations = street.observations.get("width_m", [])
    if width_observations:
        intervals = [Interval.from_value(observation.value) for observation in width_observations]
        if _has_disjoint_pair(intervals):
            variants = [
                {
                    "variant_id": chr(ord("A") + index),
                    "entry_id": observation.entry_id,
                    "fragment_id": observation.fragment_id,
                    "text": observation.text,
                    "value": Interval.from_value(observation.value).to_dict(),
                }
                for index, observation in enumerate(width_observations)
            ]
            selected_index = select_variant(
                seed,
                (street.street_id, "width_m"),
                list(range(len(variants))),
            )
            selected_interval = Interval.from_value(width_observations[selected_index].value)
            conflict = Conflict(
                conflict_id="",
                element_id=street.street_id,
                parameter="width_m",
                variants=variants,
                selected_variant_id=variants[selected_index]["variant_id"],
                selected_value=selected_interval.to_dict(),
                selected_interval=selected_interval,
                kind="interval_disjoint",
                explanation="街道宽度区间互斥；保留两侧取值并按固定种子选择一侧。",
            )
            conflicts.append(conflict)
            street.conflict_ids.append(conflict.conflict_id)
            street.effective["width_m"] = selected_interval
            street.selection_records["width_m"] = {
                "source": "conflict_variant",
                "conflict_id": conflict.conflict_id,
                "selected_variant_id": conflict.selected_variant_id,
                "selected_interval": selected_interval.to_dict(),
            }
        else:
            low = min(interval.min for interval in intervals)
            high = max(interval.max for interval in intervals)
            interval = Interval(low, high, intervals[0].unit)
            street.effective["width_m"] = interval
            street.selection_records["width_m"] = {
                "source": "merged_compatible_observations",
                "merged_interval": interval.to_dict(),
                "observation_fragment_ids": [item.fragment_id for item in width_observations],
            }
    else:
        street.effective["width_m"] = Interval(4.0, 6.0)
        street.selection_records["width_m"] = {
            "source": "default_no_observation",
            "merged_interval": Interval(4.0, 6.0).to_dict(),
            "note": "缺少街道宽度描述，采用仅用于生成的默认区间，覆盖清单会标注。",
        }
        ambiguities.append(
            {
                "ambiguity_id": "",
                "element_id": street.street_id,
                "kind": "street_width_missing",
                "detail": "未找到街道宽度说明，采用 4.0–6.0 m 的生成默认区间。",
                "fragment_ids": [],
            }
        )


def _assign_conflict_ids(conflicts: list[Conflict], ambiguities: list[dict[str, Any]]) -> None:
    for index, conflict in enumerate(conflicts, start=1):
        conflict.conflict_id = f"CF{index:03d}"
    for index, ambiguity in enumerate(ambiguities, start=1):
        ambiguity["ambiguity_id"] = f"AMB{index:03d}"


def _attach_conflict_ids(
    elements: dict[str, Element],
    street: Street,
    conflicts: list[Conflict],
    ambiguities: list[dict[str, Any]],
) -> None:
    for element in elements.values():
        element.conflict_ids = []
    street.conflict_ids = []
    for conflict in conflicts:
        if conflict.element_id == street.street_id:
            street.conflict_ids.append(conflict.conflict_id)
        elif conflict.element_id in elements:
            elements[conflict.element_id].conflict_ids.append(conflict.conflict_id)
    for ambiguity in ambiguities:
        element_id = str(ambiguity["element_id"])
        if element_id == street.street_id:
            street.ambiguity_ids.append(str(ambiguity["ambiguity_id"]))
        elif element_id in elements:
            elements[element_id].ambiguity_ids.append(str(ambiguity["ambiguity_id"]))


def _finalize_materials(elements: list[Element]) -> None:
    for element in elements:
        if element.materials:
            element.effective["material"] = element.materials[0]
            element.material_missing = False
        elif element.kind in ("building", "open_space"):
            element.effective["material"] = "unknown"
            element.material_missing = True
        # Street ground stays asphalt unless a source explicitly names a material.
        if element.kind == "street":
            element.effective.setdefault("material", element.materials[0] if element.materials else "asphalt")


def _has_disjoint_pair(intervals: Iterable[Interval], tol: float = 1e-6) -> bool:
    values = list(intervals)
    for left_index, left in enumerate(values):
        for right in values[left_index + 1 :]:
            if max(left.min, right.min) > min(left.max, right.max) + tol:
                return True
    return False


def _extract_quantities(line: str) -> dict[str, Interval]:
    quantities: dict[str, Interval] = {}
    floors = _find_quantity(line, ("层数", "楼层", "层"), floor_mode=True)
    if floors is not None:
        quantities["floors"] = floors
    depth = _find_quantity(line, ("进深", "纵深"))
    if depth is not None:
        quantities["depth_m"] = depth
    width = _find_quantity(line, ("面宽", "沿街面宽", "面阔", "开间"))
    if width is not None:
        quantities["width_m"] = width
    setback = _find_quantity(line, ("退让", "退距", "后退", "退线"))
    if setback is not None:
        quantities["setback_m"] = setback
    spacing = _find_quantity(line, ("建筑间距", "间距", "间隔"))
    if spacing is not None:
        quantities["spacing_m"] = spacing
    street_width = _find_quantity(line, ("街道宽度", "街道宽", "街宽", "巷宽", "路宽"))
    if street_width is not None and "width_m" not in quantities:
        quantities["width_m"] = street_width
    if "一车宽" in line and "width_m" not in quantities:
        quantities["width_m"] = Interval(3.0, 3.6)
    return quantities


def _find_quantity(
    line: str,
    keywords: tuple[str, ...],
    *,
    floor_mode: bool = False,
) -> Interval | None:
    for keyword in keywords:
        if floor_mode and keyword == "层":
            pattern = re.compile(rf"({NUM_TOKEN})\s*(?:{SEP_TOKEN}\s*({NUM_TOKEN}))?\s*层")
        else:
            pattern = re.compile(
                rf"{re.escape(keyword)}\s*(?:约|大约|大概|为|是|有|[:：])?\s*"
                rf"({NUM_TOKEN})\s*(?:{SEP_TOKEN}\s*({NUM_TOKEN}))?\s*(?:米|m|M)?"
            )
        match = pattern.search(line)
        if not match:
            continue
        first = _parse_number(match.group(1))
        second = _parse_number(match.group(2)) if match.group(2) else first
        if first is None or second is None:
            continue
        low, high = sorted((first, second))
        if floor_mode:
            return Interval(low, high, "count")
        return Interval(low, high, "m")
    return None


def _parse_number(token: str | None) -> float | None:
    if token is None:
        return None
    token = token.strip()
    if not token:
        return None
    try:
        return float(token)
    except ValueError:
        pass
    if token == "半":
        return 0.5
    digits = {
        "零": 0,
        "〇": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    if token in digits:
        return float(digits[token])
    if "十" in token:
        parts = token.split("十")
        if len(parts) != 2:
            return None
        tens = digits.get(parts[0], 1) if parts[0] else 1
        ones = digits.get(parts[1], 0) if parts[1] else 0
        return float(tens * 10 + ones)
    if "百" in token:
        parts = token.split("百")
        hundreds = digits.get(parts[0], 1) if parts[0] else 1
        rest = _parse_number(parts[1]) if len(parts) == 2 and parts[1] else 0
        return float(hundreds * 100 + (rest or 0))
    return None


def _extract_materials(line: str) -> list[str]:
    found: list[str] = []
    for keyword, material in _MATERIAL_PATTERNS:
        if keyword not in line:
            continue
        if material == "brick" and any(item in ("grey_brick", "permeable_brick") for item in found):
            continue
        if material not in found:
            found.append(material)
    return found


def _extract_side(line: str) -> str | None:
    for keyword, side in _SIDE_PATTERNS:
        if keyword in line:
            return side
    return None


def _text_kinds(line: str) -> list[str]:
    kinds: list[str] = []
    if any(word in line for word in _OPEN_WORDS):
        kinds.append("open_space")
    if any(word in line for word in _BUILDING_WORDS):
        kinds.append("building")
    if _has_street_signal(line):
        kinds.append("street")
    return kinds


def _refers_to_prior(line: str) -> bool:
    return any(
        phrase in line
        for phrase in (
            "同一栋",
            "同一幢",
            "同一建筑",
            "同一要素",
            "同一个",
            "该楼",
            "这栋楼",
            "该建筑",
            "这栋建筑",
            "前述",
            "上述",
            "该空地",
            "该广场",
            "前述空地",
            "前述广场",
        )
    )


def _prior_element_id(elements: dict[str, Element], kinds: list[str]) -> str | None:
    preferred: list[str] = []
    if "building" in kinds:
        preferred.append("building")
    if "open_space" in kinds:
        preferred.append("open_space")
    if not preferred:
        preferred = ["building", "open_space"]
    for kind in preferred:
        candidates = [item for item in elements.values() if item.kind == kind]
        if candidates:
            return candidates[-1].element_id
    return None


def _has_street_signal(line: str) -> bool:
    return (
        any(word in line for word in _STREET_WORDS)
        or bool(_find_quantity(line, ("街道宽度", "街道宽", "街宽", "巷宽", "路宽")))
        or "一车宽" in line
    )


def _kind_for_id(element_id: str, kinds: list[str], existing_kind: str | None) -> str:
    if existing_kind:
        return existing_kind
    upper = element_id.upper()
    if upper.startswith(("STREET", "ST-")):
        return "street"
    if upper.startswith("O") or upper.startswith("G"):
        return "open_space"
    if upper.startswith("B"):
        return "building"
    for kind in ("open_space", "building", "street"):
        if kind in kinds:
            return kind
    return "building"


def _extract_element_ids(line: str) -> list[str]:
    ids: list[str] = []
    for pattern in (
        r"[\[【(（]([A-Za-z]{1,6}[-_]?\d{1,5})[\]】)）]",
        r"(?:要素|建筑|空地|节点|商铺)\s*(?:编号\s*)?[:：]?\s*([A-Za-z]{1,6}[-_]?\d{1,5})",
    ):
        for match in re.finditer(pattern, line):
            value = match.group(1).upper()
            if re.fullmatch(r"[DQ]\d{1,4}", value):
                continue
            if value not in ids:
                ids.append(value)
    return ids


def _extract_entry_id(line: str, fallback_index: int) -> str:
    patterns = (
        r"^(?:描述|发言|访谈|记录)\s*([DdQq]?\d{1,4})\s*[:：]",
        r"[\[【]([DdQq]\d{1,4})[\]】]",
    )
    for pattern in patterns:
        match = re.search(pattern, line)
        if match:
            value = match.group(1).upper()
            return value if value.startswith(("D", "Q")) else f"D{value}"
    return f"D{fallback_index:03d}"


def _direction_values(line: str) -> list[dict[str, str]]:
    values: list[dict[str, str]] = []
    matches = list(_DIRECTION_RE.finditer(line)) + list(_DIRECTION_SHORT_RE.finditer(line))
    seen: set[str] = set()
    for match in matches:
        info = _axis_from_label(match.group(1))
        if info and info["axis"] not in seen:
            values.append(info)
            seen.add(info["axis"])
    return values


def _axis_from_label(label: str) -> dict[str, str] | None:
    if "东西" in label or "西东" in label:
        return {"axis": "EW", "axis_label": "东西向"}
    if "南北" in label or "北南" in label:
        return {"axis": "NS", "axis_label": "南北向"}
    return None


def _is_metadata_only(line: str) -> bool:
    return bool(
        re.match(
            r"^(?:访谈编号|样本编号|编号|日期|地点|受访者|记录人|备注|项目|主题)\s*[:：]",
            line,
        )
    )


def _strip_bullet(line: str) -> str:
    return re.sub(r"^[\-*•·\u2022]\s*", "", line).strip()

