"""Reference alignment, evidence-based attribution and recommendation logic."""

from __future__ import annotations

from statistics import median
from typing import Any, Iterable


PART_MAP = {
    1: "panel",
    2: "panel",
    3: "back",
}

PART_LABELS = {
    "panel": "面板",
    "soundboard": "面板",
    "top": "面板",
    "back": "背板",
    "body": "箱体",
    "brace": "音梁",
}


def _number(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _panel_thickness(record: dict[str, Any]) -> float | None:
    panel = record.get("panel", {})
    value = panel.get("thickness_mm", panel.get("avg_thickness_mm"))
    if value is None and isinstance(panel.get("thickness_by_region_mm"), dict):
        values = [_number(item) for item in panel["thickness_by_region_mm"].values()]
        values = [item for item in values if item is not None]
        if values:
            return sum(values) / len(values)
    return _number(value)


def _back_thickness(record: dict[str, Any]) -> float | None:
    back = record.get("back", {})
    value = back.get("thickness_mm", back.get("avg_thickness_mm"))
    if value is None and isinstance(back.get("thickness_by_region_mm"), dict):
        values = [_number(item) for item in back["thickness_by_region_mm"].values()]
        values = [item for item in values if item is not None]
        if values:
            return sum(values) / len(values)
    return _number(value)


def _moisture(record: dict[str, Any], part: str = "panel") -> float | None:
    section = record.get(part, {})
    return _number(
        section.get("moisture_pct", section.get("moisture_percent"))
    )


def _density(record: dict[str, Any], part: str) -> float | None:
    section = record.get(part, {})
    return _number(section.get("density_kg_m3", section.get("density_kg_per_m3")))


def build_feature_record(
    record: dict[str, Any],
    reference_record: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build the aligned dimension/material feature record used by diagnosis."""

    owner_map = record.get("resonance_owners", {})
    formant_parts = []
    for rank in (1, 2, 3):
        key = f"F{rank}"
        part = str(owner_map.get(key, PART_MAP[rank]))
        formant_parts.append(
            {
                "rank": rank,
                "name": key,
                "part": part,
                "part_label": PART_LABELS.get(part, part),
            }
        )
    panel_record = record.get("panel", {})
    thickness_regions = panel_record.get("thickness_by_region_mm", {})
    if not isinstance(thickness_regions, dict):
        thickness_regions = {}
    numeric_regions = {
        str(key): value
        for key, value in thickness_regions.items()
        if _number(value) is not None
    }
    thinnest_region = (
        min(numeric_regions, key=lambda key: float(numeric_regions[key]))
        if numeric_regions
        else None
    )
    return {
        "guitar_id": record.get("guitar_id"),
        "model": record.get("model"),
        "reference_id": (
            reference_record.get("guitar_id") if reference_record else None
        ),
        "body_dimensions_mm": record.get("body", {}),
        "panel": record.get("panel", {}),
        "back": record.get("back", {}),
        "panel_thickness_mm": _panel_thickness(record),
        "back_thickness_mm": _back_thickness(record),
        "panel_density_kg_m3": _density(record, "panel"),
        "back_density_kg_m3": _density(record, "back"),
        "panel_moisture_pct": _moisture(record, "panel"),
        "back_moisture_pct": _moisture(record, "back"),
        "panel_thickness_by_region_mm": numeric_regions,
        "thinnest_panel_region": thinnest_region,
        "reference_panel_thickness_mm": (
            _panel_thickness(reference_record) if reference_record else None
        ),
        "reference_panel_moisture_pct": (
            _moisture(reference_record, "panel") if reference_record else None
        ),
        "formant_part_alignment": formant_parts,
    }


def _median(values: Iterable[float]) -> float | None:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    return float(median(clean))


def build_reference_profile(reference_result: dict[str, Any] | None) -> dict[str, Any]:
    """Aggregate the reference sample's estimates by formant and register."""

    if not reference_result:
        return {
            "guitar_id": None,
            "formants_hz": [None, None, None],
            "bandwidths_hz": [None, None, None],
            "decay_magnitude_db_per_harmonic": None,
            "high_to_low_harmonic_energy_db": None,
            "by_register": {},
        }
    notes = [note for note in reference_result.get("notes", []) if note.get("success")]
    formant_values: list[list[float]] = [[], [], []]
    bandwidth_values: list[list[float]] = [[], [], []]
    for note in notes:
        for formant in note.get("formants", []):
            rank = int(formant.get("rank", 0))
            if 1 <= rank <= 3:
                formant_values[rank - 1].append(float(formant["frequency_hz"]))
                bandwidth_values[rank - 1].append(float(formant["bandwidth_hz"]))
    profile = {
        "guitar_id": reference_result.get("guitar_id"),
        "formants_hz": [_median(values) for values in formant_values],
        "bandwidths_hz": [_median(values) for values in bandwidth_values],
        "decay_magnitude_db_per_harmonic": _median(
            note.get("harmonics", {}).get("decay_magnitude_db_per_harmonic")
            for note in notes
        ),
        "high_to_low_harmonic_energy_db": _median(
            note.get("harmonics", {}).get("high_to_low_harmonic_energy_db")
            for note in notes
        ),
        "by_register": {},
    }
    for register in ("low", "mid", "high"):
        register_notes = [note for note in notes if note.get("register") == register]
        register_formants: list[list[float]] = [[], [], []]
        for note in register_notes:
            for formant in note.get("formants", []):
                rank = int(formant.get("rank", 0))
                if 1 <= rank <= 3:
                    register_formants[rank - 1].append(float(formant["frequency_hz"]))
        profile["by_register"][register] = {
            "formants_hz": [_median(values) for values in register_formants],
            "decay_magnitude_db_per_harmonic": _median(
                note.get("harmonics", {}).get("decay_magnitude_db_per_harmonic")
                for note in register_notes
            ),
            "high_to_low_harmonic_energy_db": _median(
                note.get("harmonics", {}).get("high_to_low_harmonic_energy_db")
                for note in register_notes
            ),
        }
    return profile


def _direction(offset_pct: float, tolerance_pct: float) -> str:
    if offset_pct > tolerance_pct:
        return "up"
    if offset_pct < -tolerance_pct:
        return "down"
    return "flat"


def _contribution_range(status: str, carve_score: float, material_score: float) -> dict[str, Any]:
    if status == "carving":
        center = 70.0 + 12.0 * min(max(carve_score, 0.0), 1.0)
        return {
            "carving_pct_range": [round(center - 10.0, 1), round(min(center + 10.0, 96.0), 1)],
            "material_pct_range": [0.0, round(max(4.0, 100.0 - center - 10.0), 1)],
        }
    if status == "material":
        center = 70.0 + 12.0 * min(max(material_score, 0.0), 1.0)
        return {
            "carving_pct_range": [0.0, round(max(4.0, 100.0 - center - 10.0), 1)],
            "material_pct_range": [round(center - 10.0, 1), round(min(center + 10.0, 96.0), 1)],
        }
    if status == "combined":
        weight = max(carve_score, 0.01) / max(carve_score + material_score, 0.02)
        center = 100.0 * weight
        half_width = 10.0
        carve_low = max(20.0, round(center - half_width, 1))
        carve_high = min(80.0, round(center + half_width, 1))
        return {
            "carving_pct_range": [carve_low, carve_high],
            "material_pct_range": [round(100.0 - carve_high, 1), round(100.0 - carve_low, 1)],
        }
    return {
        "carving_pct_range": [0.0, 0.0],
        "material_pct_range": [0.0, 0.0],
    }


def _evidence_item(
    name: str,
    record_key: str,
    observed: Any,
    reference: Any,
    tolerance: Any,
    passed: bool,
) -> dict[str, Any]:
    return {
        "name": name,
        "record_key": record_key,
        "observed": observed,
        "reference": reference,
        "tolerance": tolerance,
        "passed": bool(passed),
    }


def diagnose_note(
    note: dict[str, Any],
    feature_record: dict[str, Any],
    reference_profile: dict[str, Any],
    config: dict[str, Any],
    consensus: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Separate carving from material evidence for one analysed note."""

    diagnosis_config = config["diagnosis"]
    thickness_tolerance = float(diagnosis_config["panel_thickness_tolerance_mm"])
    moisture_tolerance = float(diagnosis_config["moisture_tolerance_pct"])
    formant_pct_tolerance = float(diagnosis_config["formant_offset_tolerance_pct"])
    formant_hz_tolerance = float(diagnosis_config["formant_offset_tolerance_hz"])
    decay_tolerance = float(
        diagnosis_config["harmonic_decay_tolerance_db_per_harmonic"]
    )
    energy_tolerance = float(diagnosis_config["high_harmonic_energy_tolerance_db"])

    current_thickness = feature_record.get("panel_thickness_mm")
    reference_thickness = feature_record.get("reference_panel_thickness_mm")
    current_moisture = feature_record.get("panel_moisture_pct")
    reference_moisture = feature_record.get("reference_panel_moisture_pct")
    register_reference = reference_profile.get("by_register", {}).get(
        note.get("register"), {}
    )
    reference_formants = register_reference.get("formants_hz") or reference_profile.get(
        "formants_hz", [None, None, None]
    )
    reference_decay = register_reference.get(
        "decay_magnitude_db_per_harmonic"
    ) or reference_profile.get("decay_magnitude_db_per_harmonic")
    reference_energy = register_reference.get(
        "high_to_low_harmonic_energy_db"
    ) or reference_profile.get("high_to_low_harmonic_energy_db")

    alignments = {int(item["rank"]): item for item in feature_record["formant_part_alignment"]}
    formant_offsets: list[dict[str, Any]] = []
    for formant in note.get("formants", []):
        rank = int(formant["rank"])
        reference_hz = (
            _number(reference_formants[rank - 1])
            if rank - 1 < len(reference_formants)
            else None
        )
        estimated_hz = float(formant["frequency_hz"])
        if reference_hz is None or reference_hz <= 0:
            offset_hz = None
            offset_pct = None
            direction = "unknown"
        else:
            offset_hz = estimated_hz - reference_hz
            offset_pct = 100.0 * offset_hz / reference_hz
            direction = _direction(offset_pct, formant_pct_tolerance)
        alignment = alignments.get(rank, {"part": PART_MAP.get(rank, "body")})
        formant_offsets.append(
            {
                "rank": rank,
                "part": alignment.get("part", PART_MAP.get(rank, "body")),
                "part_label": alignment.get(
                    "part_label",
                    PART_LABELS.get(alignment.get("part", ""), alignment.get("part", "")),
                ),
                "estimated_hz": round(estimated_hz, 6),
                "reference_hz": round(float(reference_hz), 6) if reference_hz else None,
                "offset_hz": round(float(offset_hz), 6) if offset_hz is not None else None,
                "offset_pct": round(float(offset_pct), 6) if offset_pct is not None else None,
                "direction": direction,
                "within_tolerance": (
                    None
                    if offset_hz is None
                    else bool(abs(offset_hz) <= formant_hz_tolerance)
                ),
            }
        )

    panel_offsets = [
        item
        for item in formant_offsets
        if item["part"] in {"panel", "soundboard", "top"}
        and item["offset_pct"] is not None
    ]
    low_offsets = [
        item
        for item in formant_offsets
        if item["rank"] <= 2 and item["offset_pct"] is not None
    ]
    panel_shift = (
        sum(item["offset_pct"] for item in panel_offsets) / len(panel_offsets)
        if panel_offsets
        else 0.0
    )
    low_shift = (
        sum(item["offset_pct"] for item in low_offsets) / len(low_offsets)
        if low_offsets
        else 0.0
    )

    thickness_deficit = (
        float(reference_thickness) - float(current_thickness)
        if reference_thickness is not None and current_thickness is not None
        else None
    )
    moisture_excess = (
        float(current_moisture) - float(reference_moisture)
        if current_moisture is not None and reference_moisture is not None
        else None
    )
    note_decay = note.get("harmonics", {}).get("decay_magnitude_db_per_harmonic")
    note_energy = note.get("harmonics", {}).get("high_to_low_harmonic_energy_db")
    decay_excess = (
        float(note_decay) - float(reference_decay)
        if note_decay is not None and reference_decay is not None
        else None
    )
    energy_deficit = (
        float(reference_energy) - float(note_energy)
        if note_energy is not None and reference_energy is not None
        else None
    )

    thin_ok = thickness_deficit is not None and thickness_deficit >= thickness_tolerance
    attenuation_ok = bool(
        (decay_excess is not None and decay_excess >= decay_tolerance)
        or (energy_deficit is not None and energy_deficit >= energy_tolerance)
    )
    high_attenuation_ok = attenuation_ok
    low_down_ok = bool(
        len(low_offsets) >= 2
        and all(
            item["offset_pct"] <= -formant_pct_tolerance for item in low_offsets
        )
    )
    consensus_direction_by_rank = (consensus or {}).get(
        "direction_by_rank", {}
    )
    consensus_low_down_ok = bool(
        consensus_direction_by_rank.get("1") == "down"
        and consensus_direction_by_rank.get("2") == "down"
    )
    low_down_ok = low_down_ok or consensus_low_down_ok
    moisture_high_ok = (
        moisture_excess is not None and moisture_excess >= moisture_tolerance
    )
    panel_direction = _direction(panel_shift, formant_pct_tolerance)

    carve_evidence = bool(thin_ok and high_attenuation_ok)
    material_evidence = bool(moisture_high_ok and low_down_ok)
    if carve_evidence and material_evidence:
        status = "combined"
    elif carve_evidence:
        status = "carving"
    elif material_evidence:
        status = "material"
    else:
        status = "review"

    thin_ratio = (
        min(max(float(thickness_deficit) / thickness_tolerance, 0.0), 2.5)
        if thickness_deficit is not None
        else 0.0
    )
    decay_ratio = (
        min(max(float(decay_excess) / decay_tolerance, 0.0), 2.5)
        if decay_excess is not None
        else 0.0
    )
    panel_shift_ratio = min(abs(panel_shift) / formant_pct_tolerance, 2.5)
    moisture_ratio = (
        min(max(float(moisture_excess) / moisture_tolerance, 0.0), 2.5)
        if moisture_excess is not None
        else 0.0
    )
    low_down_ratio = min(abs(min(low_shift, 0.0)) / formant_pct_tolerance, 2.5)
    carve_score = (
        0.40 * min(thin_ratio / 2.0, 1.0)
        + 0.35 * min(decay_ratio / 2.0, 1.0)
        + 0.25 * min(panel_shift_ratio / 2.0, 1.0)
        if carve_evidence
        else 0.0
    )
    material_score = (
        0.60 * min(moisture_ratio / 2.0, 1.0)
        + 0.40 * min(low_down_ratio / 2.0, 1.0)
        if material_evidence
        else 0.0
    )
    contribution = _contribution_range(status, carve_score, material_score)

    evidence = [
        _evidence_item(
            "面板厚度偏差",
            "panel.thickness_mm",
            current_thickness,
            reference_thickness,
            f"-{thickness_tolerance} mm",
            thin_ok,
        ),
        _evidence_item(
            "面板含水率偏差",
            "panel.moisture_pct",
            current_moisture,
            reference_moisture,
            f"+{moisture_tolerance}%",
            moisture_high_ok,
        ),
        _evidence_item(
            "高次谐波衰减",
            "harmonics.decay_magnitude_db_per_harmonic",
            note_decay,
            reference_decay,
            f"+{decay_tolerance} dB/harmonic",
            attenuation_ok,
        ),
        _evidence_item(
            "高/低次谐波能量差",
            "harmonics.high_to_low_harmonic_energy_db",
            note_energy,
            reference_energy,
            f"-{energy_tolerance} dB",
            bool(energy_deficit is not None and energy_deficit >= energy_tolerance),
        ),
        _evidence_item(
            "低频共振整体方向",
            "formants.F1-F2.offset_pct",
            round(low_shift, 6),
            "向参考值收敛",
            f"至少两个峰低于 -{formant_pct_tolerance}%",
            low_down_ok,
        ),
        _evidence_item(
            "面板归属共振方向",
            "formants.panel.offset_pct",
            round(panel_shift, 6),
            "0%",
            f"±{formant_pct_tolerance}%",
            panel_direction != "unknown",
        ),
    ]

    consensus = consensus or {}
    diagnosis = {
        "status": status,
        "label": {
            "carving": "修削因素",
            "material": "材料因素",
            "combined": "修削+材料组合因素",
            "review": "证据不足，待复核",
        }[status],
        "formant_offsets": formant_offsets,
        "offsets_summary": {
            "panel_average_offset_pct": round(panel_shift, 6),
            "low_formant_average_offset_pct": round(low_shift, 6),
            "panel_direction": panel_direction,
        },
        "evidence": evidence,
        "carving_score": round(carve_score, 6),
        "material_score": round(material_score, 6),
        "contribution": contribution,
        "consensus_formant_offsets": consensus,
    }
    suggestions = build_suggestions(note, diagnosis, feature_record, note.get("register"))
    return {"diagnosis": diagnosis, "suggestions": suggestions}


def build_consensus_offsets(
    notes: list[dict[str, Any]],
    reference_profile: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Use the guitar-wide formant medians for stable action-direction advice."""

    tolerance_pct = float(config["diagnosis"]["formant_offset_tolerance_pct"])
    formant_values: list[list[float]] = [[], [], []]
    for note in notes:
        if not note.get("success"):
            continue
        for formant in note.get("formants", []):
            rank = int(formant.get("rank", 0))
            if 1 <= rank <= 3:
                formant_values[rank - 1].append(float(formant["frequency_hz"]))
    medians = [_median(values) for values in formant_values]
    reference_values = reference_profile.get("formants_hz", [None, None, None])
    offsets = []
    directions: dict[str, str] = {}
    for rank, (estimated, reference) in enumerate(
        zip(medians, reference_values), start=1
    ):
        reference_number = _number(reference)
        if estimated is None or reference_number is None or reference_number <= 0:
            offsets.append(
                {
                    "rank": rank,
                    "estimated_hz": estimated,
                    "reference_hz": reference_number,
                    "offset_pct": None,
                    "direction": "unknown",
                }
            )
            directions[str(rank)] = "unknown"
            continue
        offset_pct = 100.0 * (estimated - reference_number) / reference_number
        direction = _direction(offset_pct, tolerance_pct)
        offsets.append(
            {
                "rank": rank,
                "estimated_hz": round(float(estimated), 6),
                "reference_hz": round(float(reference_number), 6),
                "offset_pct": round(float(offset_pct), 6),
                "direction": direction,
            }
        )
        directions[str(rank)] = direction
    return {
        "formants_hz": [None if value is None else round(value, 6) for value in medians],
        "offsets": offsets,
        "direction_by_rank": directions,
    }


def build_suggestions(
    note: dict[str, Any],
    diagnosis: dict[str, Any],
    feature_record: dict[str, Any],
    register: str | None,
) -> list[dict[str, Any]]:
    status = diagnosis["status"]
    offsets = diagnosis["formant_offsets"]
    suggestions: list[dict[str, Any]] = []

    consensus_directions = diagnosis.get("consensus_formant_offsets", {}).get(
        "direction_by_rank", {}
    )
    thinnest_region = feature_record.get("thinnest_panel_region")
    region_note = (
        f"；实测最薄区为 {thinnest_region}"
        if thinnest_region is not None
        else ""
    )
    if status in {"carving", "combined"}:
        panel_formants = [
            item
            for item in offsets
            if item["part"] in {"panel", "soundboard", "top"}
        ]
        for index, formant in enumerate(panel_formants, start=1):
            direction = consensus_directions.get(
                str(formant["rank"]), formant["direction"]
            )
            panel_is_thin = (
                feature_record.get("panel_thickness_mm") is not None
                and feature_record.get("reference_panel_thickness_mm") is not None
                and float(feature_record["panel_thickness_mm"])
                < float(feature_record["reference_panel_thickness_mm"])
            )
            if direction == "down" and not panel_is_thin:
                action_type = "panel_carving"
                location = (
                    "面板上侧音梁附近"
                    if int(formant["rank"]) == 1
                    else "面板下侧音梁附近"
                )
                action = (
                    f"仅在{location}做小范围、对称的毫米级修削，避免触及音梁胶合线；"
                    f"每次修削后重新录制参考音{region_note}。"
                )
                expected_direction = "up"
            else:
                action_type = "brace_adjustment"
                location = (
                    "下琴马与下侧音梁之间"
                    if int(formant["rank"]) == 1
                    else "上侧音梁与琴颈连接区域"
                )
                action = (
                    f"停止继续削薄面板；在{location}增加轻质小音梁或补强贴片，"
                    f"先做可逆夹持试装并复测{region_note}。"
                )
                expected_direction = "down"
            suggestions.append(
                {
                    "suggestion_id": f"{note['note_id']}-S{index}",
                    "type": action_type,
                    "in_carving_worklist": True,
                    "target_formant": f"F{formant['rank']}",
                    "target_formant_part": formant["part"],
                    "target_frequency_hz": formant["estimated_hz"],
                    "evidence": [
                        {
                            "record_key": "panel.thickness_mm",
                            "value": feature_record.get("panel_thickness_mm"),
                            "reference": feature_record.get("reference_panel_thickness_mm"),
                        },
                        {
                            "record_key": "panel.thickness_by_region_mm",
                            "value": feature_record.get(
                                "panel_thickness_by_region_mm"
                            ),
                            "thinnest_region": thinnest_region,
                        },
                        {
                            "record_key": "harmonics.decay_magnitude_db_per_harmonic",
                            "value": note.get("harmonics", {}).get(
                                "decay_magnitude_db_per_harmonic"
                            ),
                        },
                        {
                            "record_key": f"formants.F{formant['rank']}.offset_pct",
                            "value": formant.get("offset_pct"),
                            "direction": direction,
                        },
                    ],
                    "adjustment_location": location,
                    "action": action,
                    "expected_formant_shift_direction": expected_direction,
                    "expected_shift_pct_range": (
                        [1.5, 4.0] if expected_direction == "down" else [0.8, 2.5]
                    ),
                }
            )

    if status in {"material", "combined"}:
        suggestions.append(
            {
                "suggestion_id": f"{note['note_id']}-M1",
                "type": "material_conditioning",
                "in_carving_worklist": False,
                "target_formant": "F1-F3",
                "target_formant_part": "panel/back",
                "target_frequency_hz": [
                    item["estimated_hz"] for item in offsets[:3]
                ],
                "evidence": [
                    {
                        "record_key": "panel.moisture_pct",
                        "value": feature_record.get("panel_moisture_pct"),
                        "reference": feature_record.get("reference_panel_moisture_pct"),
                    },
                    {
                        "record_key": "formants.F1-F2.offset_pct",
                        "value": diagnosis["offsets_summary"][
                            "low_formant_average_offset_pct"
                        ],
                        "direction": "down",
                    },
                ],
                "adjustment_location": "面板与背板的整体含水率控制",
                "action": (
                    "暂停修削；将琴体置于 45%-55% RH 环境缓慢平衡至参考含水率，"
                    "每 7 天复测面板/背板含水率与 F1-F3。"
                ),
                "expected_formant_shift_direction": "up",
                "expected_shift_pct_range": [1.0, 4.5],
            }
        )

    if status == "review":
        suggestions.append(
            {
                "suggestion_id": f"{note['note_id']}-R1",
                "type": "supplement_measurement",
                "in_carving_worklist": False,
                "target_formant": "F1-F3",
                "target_formant_part": "panel/back",
                "target_frequency_hz": [
                    item["estimated_hz"] for item in offsets[:3]
                ],
                "evidence": [
                    {
                        "record_key": "panel.thickness_mm",
                        "value": feature_record.get("panel_thickness_mm"),
                    },
                    {
                        "record_key": "panel.moisture_pct",
                        "value": feature_record.get("panel_moisture_pct"),
                    },
                    {
                        "record_key": "formants.panel.offset_pct",
                        "value": diagnosis["offsets_summary"][
                            "panel_average_offset_pct"
                        ],
                    },
                ],
                "adjustment_location": "不进入修削清单",
                "action": (
                    "补充测量面板上/中/下三处厚度、面板与背板含水率，"
                    "并在相同温湿度下重录同一参考音后再复核；本次不提出修削量。"
                ),
                "expected_formant_shift_direction": "unknown",
                "expected_shift_pct_range": None,
            }
        )
    return suggestions


def build_guitar_worklist(notes: list[dict[str, Any]]) -> dict[str, Any]:
    carving: list[dict[str, Any]] = []
    material_controls: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = []
    for note in notes:
        if not note.get("success"):
            continue
        status = note["diagnosis"]["status"]
        for suggestion in note["suggestions"]:
            if suggestion["in_carving_worklist"]:
                carving.append(
                    {
                        "note_id": note["note_id"],
                        "register": note["register"],
                        "suggestion_id": suggestion["suggestion_id"],
                        "type": suggestion["type"],
                        "target_formant": suggestion["target_formant"],
                        "location": suggestion["adjustment_location"],
                        "expected_direction": suggestion[
                            "expected_formant_shift_direction"
                        ],
                    }
                )
            elif suggestion["type"] == "material_conditioning":
                material_controls.append(
                    {
                        "note_id": note["note_id"],
                        "register": note["register"],
                        "suggestion_id": suggestion["suggestion_id"],
                        "target_formant": suggestion["target_formant"],
                        "expected_direction": suggestion[
                            "expected_formant_shift_direction"
                        ],
                    }
                )
        if status == "review":
            review.append(
                {
                    "note_id": note["note_id"],
                    "register": note["register"],
                    "reason": "厚度/含水率证据与共振方向未形成闭环",
                }
            )
    return {
        "carving_worklist": carving,
        "material_control_list": material_controls,
        "review_list": review,
    }
