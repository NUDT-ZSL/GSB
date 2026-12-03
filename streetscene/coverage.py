"""Element coverage, range-realization ambiguities, conflict-choice trace and truth checks."""

from __future__ import annotations

import math
from typing import Any

from .builder import SceneBuildResult
from .models import Element, Interval
from .parser import ParseResult


PARAM_KEYS = ("floors", "depth_m", "width_m", "setback_m", "spacing_m")


def build_coverage_report(
    parse_result: ParseResult,
    build_result: SceneBuildResult,
    *,
    truth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    block_by_element = {
        block["element_id"]: block for block in build_result.blocks if block["element_id"]
    }
    zone_by_element = {
        zone["element_id"]: zone
        for zone in build_result.ground_zones
        if zone.get("element_id")
    }
    items = []
    street_item, street_endpoint, street_ambiguities = _street_coverage(parse_result, build_result)
    items.append(street_item)
    for element in parse_result.elements:
        item, endpoint, ambiguities = _element_coverage(element, block_by_element, zone_by_element)
        items.append(item)

    covered = [item["element_id"] for item in items if item["status"] == "covered"]
    partial_status = [item["element_id"] for item in items if item["status"] == "partial"]
    missing = [item["element_id"] for item in items if item["status"] == "missing"]
    endpoint_items = [
        endpoint
        for item in items
        for endpoint in item.get("partial_endpoint_coverage", [])
    ]
    range_ambiguities = [
        ambiguity
        for item in items
        for ambiguity in item.get("range_realization_ambiguities", [])
    ]
    material_ambiguities = [
        ambiguity
        for item in items
        for ambiguity in item.get("material_ambiguities", [])
    ]

    conflict_traces = _conflict_traces(parse_result, block_by_element, zone_by_element)
    truth_validation = (
        validate_against_truth(parse_result, items, truth) if truth is not None else None
    )
    report = {
        "schema_version": "1.0",
        "definition": (
            "以空间要素表为基准逐项核对。covered 表示要素在场景中有对应体块/地面分区且描述参数均有实现；"
            "partial 表示缺少参数或实现值越出区间；missing 表示场景无对应表示。"
        ),
        "seed": build_result.scene["seed"],
        "items": items,
        "covered_elements": covered,
        "partial_elements": partial_status,
        "missing_elements": missing,
        "partial_endpoint_elements": endpoint_items,
        "range_realization_ambiguities": range_ambiguities,
        "material_ambiguities": material_ambiguities,
        "conflicted_elements": conflict_traces,
        "conflict_choice_trace_complete": all(
            trace.get("selected_variant_id") is not None for trace in conflict_traces
        ),
        "summary": {
            "item_count": len(items),
            "covered_count": len(covered),
            "partial_count": len(partial_status),
            "missing_count": len(missing),
            "partial_endpoint_count": len(endpoint_items),
            "conflict_trace_count": len(conflict_traces),
            "all_described_elements_present": not missing,
        },
        "truth_validation": truth_validation,
    }
    return report


def _element_coverage(
    element: Element,
    block_by_element: dict[str, dict[str, Any]],
    zone_by_element: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    block = block_by_element.get(element.element_id)
    zone = zone_by_element.get(element.element_id)
    object_info: dict[str, Any] | None = None
    actual_values: dict[str, Any] = {}
    if element.kind == "building" and block is not None:
        object_info = {
            "representation": "building_block",
            "block_id": block["block_id"],
            "center": block["center"],
            "size": block["size"],
            "orientation_deg": block["orientation_deg"],
            "material_id": block["material_id"],
        }
        actual_values = {
            "floors": int(block["floors"]),
            "depth_m": float(block["depth_m"]),
            "width_m": float(block["width_m"]),
            "setback_m": float(block["setback_m"]),
            "spacing_m": float(block["spacing_m"]),
            "material": block["material"],
        }
    elif element.kind == "open_space" and zone is not None:
        object_info = {
            "representation": "ground_zone",
            "zone_id": zone["zone_id"],
            "bounds_xz": zone["bounds_xz"],
            "center": zone.get("center"),
            "material_id": zone["material_id"],
        }
        actual_values = {
            "depth_m": float(zone["depth_m"]),
            "width_m": float(zone["width_m"]),
            "material": zone["material"],
        }
    elif zone is not None:
        object_info = {
            "representation": "ground_zone",
            "zone_id": zone["zone_id"],
            "bounds_xz": zone["bounds_xz"],
        }

    parameter_checks: dict[str, Any] = {}
    endpoint_coverage: list[dict[str, Any]] = []
    range_ambiguities: list[dict[str, Any]] = []
    material_ambiguities: list[dict[str, Any]] = []
    partial = False
    for parameter in PARAM_KEYS:
        observations = element.observations.get(parameter, [])
        source_interval = element.interval(parameter)
        actual = actual_values.get(parameter)
        if source_interval is None and actual is None:
            continue
        if source_interval is None:
            parameter_checks[parameter] = {
                "status": "missing_source_parameter",
                "actual_value": _round(actual),
                "ambiguity_id": f"COV-{element.element_id}-{parameter}-DEFAULT",
                "note": "描述未给该参数，生成器使用默认参数；不能视为完整覆盖。",
            }
            partial = True
            continue
        inside = actual is not None and source_interval.contains(float(actual), tol=1e-6)
        endpoint_touched = _endpoint_name(float(actual), source_interval) if actual is not None else None
        checks = {
            "source_interval": source_interval.to_dict(),
            "actual_value": _round(actual),
            "inside_interval": inside,
            "range_coverage": "exact_point" if source_interval.is_point else (
                f"point_at_{endpoint_touched}_endpoint" if endpoint_touched else "interior_point"
            ),
            "observation_count": len(observations),
            "observation_fragment_ids": [item.fragment_id for item in observations],
            "endpoint_touched": endpoint_touched is not None,
        }
        parameter_checks[parameter] = checks
        if not source_interval.is_point:
            ambiguity = {
                "ambiguity_id": f"COV-{element.element_id}-{parameter}-RANGE",
                "element_id": element.element_id,
                "parameter": parameter,
                "kind": "single_realization_of_interval",
                "source_interval": source_interval.to_dict(),
                "realized_value": _round(actual),
                "coverage_limitation": (
                    "区块只实现区间中的一个点值，不是区间本身；居民讨论时需注意其余可能取值未被展示。"
                ),
            }
            range_ambiguities.append(ambiguity)
            if endpoint_touched:
                endpoint = {
                    "ambiguity_id": f"COV-{element.element_id}-{parameter}-ENDPOINT",
                    "element_id": element.element_id,
                    "parameter": parameter,
                    "source_interval": source_interval.to_dict(),
                    "realized_value": _round(actual),
                    "endpoint": endpoint_touched,
                    "detail": "场景仅取到描述区间的一个端点，区间中段与另一端未被显式呈现。",
                }
                endpoint_coverage.append(endpoint)
        if not inside:
            partial = True

    material = element.effective.get("material")
    if material is not None:
        source_missing = bool(element.material_missing)
        material_inside = True
        if not source_missing and element.materials:
            material_inside = str(material) in element.materials
        parameter_checks["material"] = {
            "source_materials": list(element.materials),
            "material_missing": source_missing,
            "actual_material": material,
            "material_id": actual_values.get("material_id"),
            "inside_source_categories": material_inside,
        }
        if source_missing:
            material_ambiguities.append(
                {
                    "ambiguity_id": f"COV-{element.element_id}-MATERIAL-MISSING",
                    "element_id": element.element_id,
                    "parameter": "material",
                    "kind": "source_material_missing",
                    "actual_material": material,
                    "detail": "来源未描述材质，场景以 unknown=0 调色板占位；未推断为真实材质。",
                }
            )
        if not material_inside:
            partial = True

    if object_info is None:
        status = "missing"
    elif partial:
        status = "partial"
    else:
        status = "covered"
    item = {
        "element_id": element.element_id,
        "kind": element.kind,
        "status": status,
        "representation": object_info,
        "source_side": element.side,
        "parameter_checks": parameter_checks,
        "partial_endpoint_coverage": endpoint_coverage,
        "range_realization_ambiguities": range_ambiguities,
        "material_ambiguities": material_ambiguities,
        "conflict_ids": list(element.conflict_ids),
        "ambiguity_ids": list(element.ambiguity_ids),
    }
    return item, endpoint_coverage, material_ambiguities


def _street_coverage(
    parse_result: ParseResult,
    build_result: SceneBuildResult,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    zone = next(
        (item for item in build_result.ground_zones if item["zone_id"] == "GND-STREET"),
        None,
    )
    source_interval = parse_result.street.interval("width_m")
    actual_width = None if zone is None else float(zone["width_m"])
    checks: dict[str, Any] = {}
    endpoints: list[dict[str, Any]] = []
    ambiguities: list[dict[str, Any]] = []
    partial = False
    if source_interval is not None and actual_width is not None:
        inside = source_interval.contains(actual_width, tol=1e-6)
        endpoint = _endpoint_name(actual_width, source_interval)
        checks["width_m"] = {
            "source_interval": source_interval.to_dict(),
            "actual_value": _round(actual_width),
            "inside_interval": inside,
            "source_selection": parse_result.street.selection_records.get("width_m", {}).get("source"),
            "generator_default_used": parse_result.street.selection_records.get("width_m", {}).get("source")
            == "default_no_observation",
            "endpoint_touched": endpoint is not None,
            "range_coverage": "exact_point" if source_interval.is_point else (
                f"point_at_{endpoint}_endpoint" if endpoint else "interior_point"
            ),
        }
        if checks["width_m"]["generator_default_used"]:
            partial = True
        if not source_interval.is_point:
            ambiguities.append(
                {
                    "ambiguity_id": "COV-STREET-001-WIDTH-RANGE",
                    "element_id": parse_result.street.street_id,
                    "parameter": "width_m",
                    "kind": "single_realization_of_interval",
                    "source_interval": source_interval.to_dict(),
                    "realized_value": _round(actual_width),
                }
            )
            if endpoint:
                endpoints.append(
                    {
                        "ambiguity_id": "COV-STREET-001-WIDTH-ENDPOINT",
                        "element_id": parse_result.street.street_id,
                        "parameter": "width_m",
                        "source_interval": source_interval.to_dict(),
                        "realized_value": _round(actual_width),
                        "endpoint": endpoint,
                    }
                )
        if not inside:
            partial = True
    item = {
        "element_id": parse_result.street.street_id,
        "kind": "street",
        "status": "covered" if zone is not None and not partial else ("missing" if zone is None else "partial"),
        "representation": (
            {
                "representation": "ground_zone",
                "zone_id": zone["zone_id"],
                "bounds_xz": zone["bounds_xz"],
                "axis": parse_result.street.effective.get("axis"),
            }
            if zone is not None
            else None
        ),
        "parameter_checks": checks,
        "partial_endpoint_coverage": endpoints,
        "range_realization_ambiguities": ambiguities,
        "material_ambiguities": [],
        "conflict_ids": list(parse_result.street.conflict_ids),
        "ambiguity_ids": [
            ambiguity["ambiguity_id"]
            for ambiguity in parse_result.ambiguities
            if ambiguity["element_id"] == parse_result.street.street_id
        ],
    }
    return item, endpoints, ambiguities


def _conflict_traces(
    parse_result: ParseResult,
    block_by_element: dict[str, dict[str, Any]],
    zone_by_element: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    traces = []
    for conflict in parse_result.conflicts:
        if conflict.element_id == parse_result.street.street_id:
            realized = parse_result.street.effective.get(conflict.parameter)
            scene_target = "scene.street"
        elif conflict.element_id in block_by_element:
            block = block_by_element[conflict.element_id]
            realized = block.get("parameter_realization", {}).get(conflict.parameter, {}).get("value")
            if conflict.parameter == "floors":
                realized = block.get("floors")
            scene_target = f"{block['block_id']}.{conflict.parameter}"
        elif conflict.element_id in zone_by_element:
            zone = zone_by_element[conflict.element_id]
            realized = zone.get("parameter_realization", {}).get(conflict.parameter, {}).get("value")
            scene_target = f"{zone['zone_id']}.{conflict.parameter}"
        else:
            realized = None
            scene_target = None
        traces.append(
            {
                "conflict_id": conflict.conflict_id,
                "element_id": conflict.element_id,
                "parameter": conflict.parameter,
                "kind": conflict.kind,
                "all_variants_preserved": conflict.variants,
                "selected_variant_id": conflict.selected_variant_id,
                "selected_source_interval_or_category": (
                    conflict.selected_interval.to_dict()
                    if conflict.selected_interval is not None
                    else conflict.selected_value
                ),
                "realized_scene_value": _round(realized) if isinstance(realized, (int, float)) else realized,
                "scene_target": scene_target,
                "decision_explanation": conflict.explanation,
            }
        )
    return traces


def validate_against_truth(
    parse_result: ParseResult,
    coverage_items: list[dict[str, Any]],
    truth: dict[str, Any],
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    expected_sample_id = truth.get("sample_id")
    actual_sample_id = parse_result.sample_id
    sample_id_match = expected_sample_id is None or expected_sample_id == actual_sample_id
    if not sample_id_match:
        errors.append(
            {
                "check": "sample_id",
                "kind": "sample_id_mismatch",
                "expected": expected_sample_id,
                "actual": actual_sample_id,
            }
        )
    expected_elements = {item["element_id"]: item for item in truth.get("elements", [])}
    extracted_elements = {item.element_id: item for item in parse_result.elements}
    expected_ids = set(expected_elements)
    extracted_ids = set(extracted_elements)
    missing = sorted(expected_ids - extracted_ids)
    extra = sorted(extracted_ids - expected_ids)
    if missing:
        errors.append({"check": "element_ids", "kind": "missing_elements", "ids": missing})
    if extra:
        errors.append({"check": "element_ids", "kind": "unexpected_elements", "ids": extra})

    interval_mismatches = []
    material_mismatches = []
    missing_material_mismatches = []
    for element_id in sorted(expected_ids & extracted_ids):
        expected = expected_elements[element_id]
        element = extracted_elements[element_id]
        for parameter in ("floors", "depth_m", "width_m", "setback_m", "spacing_m"):
            truth_interval = expected.get(parameter)
            if truth_interval is None:
                continue
            expected_interval = Interval(
                float(truth_interval["min"]), float(truth_interval["max"]), str(truth_interval.get("unit", "count" if parameter == "floors" else "m"))
            )
            observations = [
                Interval.from_value(item.value) for item in element.observations.get(parameter, [])
            ]
            if not any(
                abs(item.min - expected_interval.min) <= 1e-6
                and abs(item.max - expected_interval.max) <= 1e-6
                for item in observations
            ):
                interval_mismatches.append(
                    {
                        "element_id": element_id,
                        "parameter": parameter,
                        "expected": expected_interval.to_dict(),
                        "observed": [item.to_dict() for item in observations],
                    }
                )
        if expected.get("material_missing"):
            if not element.material_missing:
                missing_material_mismatches.append(
                    {
                        "element_id": element_id,
                        "expected_missing": True,
                        "observed_materials": element.materials,
                    }
                )
        elif expected.get("material") and expected["material"] not in element.materials:
            material_mismatches.append(
                {
                    "element_id": element_id,
                    "expected": expected["material"],
                    "observed": element.materials,
                }
            )
    if interval_mismatches:
        errors.append(
            {
                "check": "intervals",
                "kind": "truth_interval_not_preserved",
                "items": interval_mismatches,
            }
        )
    if material_mismatches:
        errors.append(
            {"check": "materials", "kind": "material_mismatch", "items": material_mismatches}
        )
    if missing_material_mismatches:
        errors.append(
            {
                "check": "materials",
                "kind": "missing_material_not_marked",
                "items": missing_material_mismatches,
            }
        )

    conflict_checks = []
    for expected in truth.get("conflicts", []):
        actual = next(
            (
                conflict
                for conflict in parse_result.conflicts
                if conflict.element_id == expected["element_id"]
                and conflict.parameter == expected["parameter"]
            ),
            None,
        )
        if actual is None:
            conflict_checks.append(
                {
                    "expected_conflict": expected,
                    "matched": False,
                    "error": "conflict_not_extracted",
                }
            )
            continue
        variants_match = _variants_match(expected.get("values", []), actual.variants)
        selected_match = _selected_match(expected.get("expected_selected_value"), actual.selected_value)
        item = {
            "conflict_id": expected.get("conflict_id"),
            "actual_conflict_id": actual.conflict_id,
            "element_id": expected["element_id"],
            "parameter": expected["parameter"],
            "variants_match": variants_match,
            "selected_value_match": selected_match,
            "recorded_both_sides": len(actual.variants) >= len(expected.get("values", [])),
            "conflict_id_match": expected.get("conflict_id") in (None, actual.conflict_id),
        }
        conflict_checks.append(item)
        if not variants_match:
            errors.append(
                {
                    "check": "conflicts",
                    "kind": "variant_values_mismatch",
                    "conflict_id": expected.get("conflict_id"),
                }
            )
        if not selected_match:
            errors.append(
                {
                    "check": "conflicts",
                    "kind": "selected_value_mismatch",
                    "conflict_id": expected.get("conflict_id"),
                }
            )
        if not item["conflict_id_match"]:
            errors.append(
                {
                    "check": "conflicts",
                    "kind": "conflict_id_mismatch",
                    "expected": expected.get("conflict_id"),
                    "actual": actual.conflict_id,
                }
            )

    extra_conflicts = []
    expected_keys = {
        (item["element_id"], item["parameter"]) for item in truth.get("conflicts", [])
    }
    for conflict in parse_result.conflicts:
        key = (conflict.element_id, conflict.parameter)
        if key not in expected_keys:
            extra_conflicts.append({"conflict_id": conflict.conflict_id, "key": [key[0], key[1]]})
    if extra_conflicts:
        errors.append(
            {"check": "conflicts", "kind": "unexpected_conflicts", "items": extra_conflicts}
        )

    street_truth = truth.get("street", {})
    street_width_truth = street_truth.get("width_m")
    street_width_mismatch = None
    if street_width_truth is not None:
        expected_width = Interval(
            float(street_width_truth["min"]),
            float(street_width_truth["max"]),
            str(street_width_truth.get("unit", "m")),
        )
        width_observations = [
            Interval.from_value(item.value)
            for item in parse_result.street.observations.get("width_m", [])
        ]
        if not any(
            abs(item.min - expected_width.min) <= 1e-6
            and abs(item.max - expected_width.max) <= 1e-6
            for item in width_observations
        ):
            street_width_mismatch = {
                "expected": expected_width.to_dict(),
                "observed": [item.to_dict() for item in width_observations],
            }
            errors.append(
                {
                    "check": "street_width",
                    "kind": "street_width_truth_not_preserved",
                    "item": street_width_mismatch,
                }
            )
    axis_conflict = next(
        (
            item
            for item in truth.get("conflicts", [])
            if item.get("element_id") == parse_result.street.street_id and item.get("parameter") == "axis"
        ),
        None,
    )
    expected_axis = (
        axis_conflict.get("expected_selected_value", {}).get("axis")
        if axis_conflict is not None
        else street_truth.get("axis")
    )
    actual_axis = parse_result.street.effective.get("axis")
    axis_match = expected_axis == actual_axis
    if not axis_match:
        errors.append(
            {
                "check": "street_direction",
                "kind": "axis_mismatch",
                "expected": expected_axis,
                "actual": actual_axis,
            }
        )

    expected_missing_materials = set(truth.get("missing_material_element_ids", []))
    actual_missing_materials = {
        element.element_id for element in parse_result.elements if element.material_missing
    }
    missing_material_match = expected_missing_materials == actual_missing_materials
    if not missing_material_match:
        errors.append(
            {
                "check": "material_missing",
                "kind": "missing_material_set_mismatch",
                "expected": sorted(expected_missing_materials),
                "actual": sorted(actual_missing_materials),
            }
        )

    items_by_id = {item["element_id"]: item for item in coverage_items}
    expected_covered = [
        element_id for element_id in truth.get("expected_element_ids", [])
        if items_by_id.get(element_id, {}).get("status") == "covered"
    ]
    coverage_missing = [
        element_id for element_id in truth.get("expected_element_ids", [])
        if items_by_id.get(element_id, {}).get("status") != "covered"
    ]
    if coverage_missing:
        errors.append(
            {
                "check": "coverage",
                "kind": "truth_elements_not_fully_covered",
                "ids": coverage_missing,
            }
        )

    return {
        "passed": len(errors) == 0,
        "sample_id": truth.get("sample_id"),
        "truth_file": truth.get("text_file"),
        "checks": {
            "sample_id_expected": expected_sample_id,
            "sample_id_actual": actual_sample_id,
            "sample_id_match": sample_id_match,
            "expected_element_count": len(expected_ids),
            "extracted_element_count": len(extracted_ids),
            "missing_element_ids": missing,
            "unexpected_element_ids": extra,
            "interval_mismatches": interval_mismatches,
            "material_mismatches": material_mismatches,
            "missing_material_set_match": missing_material_match,
            "conflicts": conflict_checks,
            "unexpected_conflicts": extra_conflicts,
            "street_axis_expected": expected_axis,
            "street_axis_actual": actual_axis,
            "street_axis_match": axis_match,
            "street_width_truth": None if street_width_truth is None else {
                "expected": {
                    "min": float(street_width_truth["min"]),
                    "max": float(street_width_truth["max"]),
                },
                "mismatch": street_width_mismatch,
                "match": street_width_mismatch is None,
            },
            "truth_elements_fully_covered": expected_covered,
            "truth_elements_not_fully_covered": coverage_missing,
        },
        "errors": errors,
    }


def _variants_match(expected_values: list[dict[str, Any]], actual_variants: list[dict[str, Any]]) -> bool:
    if len(expected_values) != len(actual_variants):
        return False
    expected_norm = [_norm_value(item) for item in expected_values]
    actual_norm = [_norm_value(item["value"]) for item in actual_variants]
    for expected in expected_norm:
        if not any(_values_equal(expected, actual) for actual in actual_norm):
            return False
    return True


def _selected_match(expected: Any, actual: Any) -> bool:
    if expected is None:
        return True
    return _values_equal(_norm_value(expected), _norm_value(actual))


def _norm_value(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        if "axis" in value:
            return {"axis": value["axis"]}
        if "min" in value and "max" in value:
            return {"min": round(float(value["min"]), 6), "max": round(float(value["max"]), 6)}
    return {"value": value}


def _values_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return left == right


def _endpoint_name(value: float, interval: Interval, tol: float = 1e-6) -> str | None:
    if abs(value - interval.min) <= tol:
        return "lower"
    if abs(value - interval.max) <= tol:
        return "upper"
    return None


def _round(value: Any, digits: int = 6) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (int, float)):
        return float(round(float(value), digits))
    return value

