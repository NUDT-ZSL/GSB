from __future__ import annotations

from pathlib import Path
from typing import Any

from .constants import DESIGN_ISSUE_CODES, TIER_ORDER
from .models import DesignBundle, Requirement, ZoneDesign
from .utils import (
    coerce_float,
    coerce_int,
    normalize_species,
    read_json,
    round_number,
    stable_hash,
)


def _issue(
    code: str,
    message: str,
    *,
    zone_id: str | None = None,
    species: str | None = None,
    tier: str | None = None,
    entry_id: str | None = None,
    severity: str = "error",
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "zone_id": zone_id,
        "species": species,
        "tier": tier,
        "entry_id": entry_id,
        "description": DESIGN_ISSUE_CODES.get(code, ""),
    }


def _rotation_tier_order(payload: dict[str, Any], entries: list[dict[str, Any]]) -> tuple[str, ...]:
    provided = payload.get("tier_order")
    if isinstance(provided, list):
        ordered = [str(item) for item in provided if str(item).strip()]
    else:
        ordered = []
    for entry in entries:
        tier = str(entry.get("tier", "")).strip()
        if tier and tier not in ordered:
            ordered.append(tier)
    for tier in TIER_ORDER:
        if tier not in ordered:
            ordered.append(tier)
    return tuple(ordered)


def _parse_rotation(
    rotation_path: Path,
) -> tuple[str, tuple[str, ...], list[dict[str, Any]], dict[tuple[str, str], dict[str, Any]]]:
    payload = read_json(rotation_path)
    if not isinstance(payload, dict):
        raise ValueError("rotation table must be a JSON object")
    rotation_version = str(
        payload.get("rotation_version", payload.get("version", rotation_path.stem))
    )
    raw_entries = payload.get("entries", payload.get("rotations", []))
    if not isinstance(raw_entries, list):
        raise ValueError("rotation table entries must be a list")

    issues: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            issues.append(
                _issue(
                    "D_INVALID_ROTATION_ENTRY",
                    f"rotation entry {index} is not an object",
                    entry_id=f"rotation-index-{index}",
                )
            )
            continue
        species = normalize_species(str(raw.get("species", raw.get("plant_species", ""))))
        tier = str(raw.get("tier", raw.get("season_tier", ""))).strip()
        target = coerce_float(
            raw.get("target_duration_s", raw.get("expected_duration_s", raw.get("duration_s")))
        )
        min_shots = coerce_int(raw.get("min_shots", raw.get("minimum_shots", 1)), 1)
        priority = coerce_int(raw.get("priority"))
        if not species or not tier or target is None or target <= 0 or min_shots is None or min_shots < 1:
            issues.append(
                _issue(
                    "D_INVALID_ROTATION_ENTRY",
                    f"rotation entry {index} has invalid species/tier/duration/min_shots",
                    species=species or None,
                    tier=tier or None,
                    entry_id=str(raw.get("entry_id", f"rotation-index-{index}")),
                )
            )
            continue
        key = (species, tier)
        if key in seen:
            issues.append(
                _issue(
                    "D_DUPLICATE_ROTATION_ENTRY",
                    f"duplicate rotation entry for {species}/{tier}",
                    species=species,
                    tier=tier,
                    entry_id=str(raw.get("entry_id", "")),
                )
            )
            continue
        seen.add(key)
        entry_id = str(
            raw.get(
                "entry_id",
                "rot-"
                + stable_hash({"species": species, "tier": tier}, length=10),
            )
        )
        entry = {
            "entry_id": entry_id,
            "species": species,
            "tier": tier,
            "priority": priority,
            "min_shots": int(min_shots),
            "target_duration_s": round_number(float(target)),
            "raw": raw,
        }
        entries.append(entry)

    tier_order = _rotation_tier_order(payload, entries)
    tier_rank = {tier: index + 1 for index, tier in enumerate(tier_order)}
    for entry in entries:
        if entry["priority"] is None:
            entry["priority"] = tier_rank.get(entry["tier"], len(tier_rank) + 1)
    entries.sort(
        key=lambda item: (
            tier_rank.get(item["tier"], len(tier_rank) + 1),
            int(item["priority"]),
            item["species"],
            item["entry_id"],
        )
    )
    index = {(entry["species"], entry["tier"]): entry for entry in entries}
    return rotation_version, tier_order, entries, index


def _zone_map_ids(design: dict[str, Any], design_path: Path, override: Path | None) -> set[str]:
    zone_map_value = override
    if zone_map_value is None:
        embedded = design.get("zone_map")
        if isinstance(embedded, dict) and "zones" in embedded:
            raw_zones = embedded.get("zones", [])
            return {
                str(item.get("zone_id", item.get("id")))
                for item in raw_zones
                if isinstance(item, dict) and (item.get("zone_id") or item.get("id"))
            }
        path_value = design.get("zone_map_path")
        if path_value:
            zone_map_value = Path(str(path_value))
            if not zone_map_value.is_absolute():
                zone_map_value = design_path.parent / zone_map_value
    if zone_map_value is None:
        return set()
    payload = read_json(zone_map_value)
    if isinstance(payload, list):
        zones = payload
    elif isinstance(payload, dict):
        zones = payload.get("zones", [])
    else:
        zones = []
    if isinstance(zones, dict):
        return {str(key) for key in zones}
    return {
        str(item.get("zone_id", item.get("id")))
        for item in zones
        if isinstance(item, dict) and (item.get("zone_id") or item.get("id"))
    }


def _zone_plant_specs(zone: dict[str, Any]) -> list[dict[str, Any]]:
    values = zone.get("plants", zone.get("plant_species", zone.get("species", [])))
    if not isinstance(values, list):
        return []
    specs: list[dict[str, Any]] = []
    for value in values:
        if isinstance(value, str):
            species = normalize_species(value)
            if species:
                specs.append({"species": species, "tiers": None})
        elif isinstance(value, dict):
            species = normalize_species(
                str(value.get("species", value.get("plant_species", value.get("name", ""))))
            )
            tiers_value = value.get("tiers", value.get("season_tiers"))
            tiers = None
            if isinstance(tiers_value, list):
                tiers = [str(tier).strip() for tier in tiers_value if str(tier).strip()]
            if species:
                specs.append({"species": species, "tiers": tiers})
    return specs


def load_design(
    design_path: Path,
    rotation_path: Path,
    zone_map_override: Path | None = None,
) -> DesignBundle:
    design_path = design_path.resolve()
    rotation_path = rotation_path.resolve()
    design = read_json(design_path)
    if not isinstance(design, dict):
        raise ValueError("planting design must be a JSON object")
    rotation_version, tier_order, rotation_entries, rotation_index = _parse_rotation(rotation_path)
    tier_rank = {tier: index + 1 for index, tier in enumerate(tier_order)}
    issues: list[dict[str, Any]] = []

    defaults = design.get("defaults", {})
    if not isinstance(defaults, dict):
        defaults = {}
    default_limit = coerce_float(
        defaults.get("total_duration_limit_s", defaults.get("max_zone_duration_s", 20.0)),
        20.0,
    )
    default_min_shot = coerce_float(
        defaults.get("min_shot_duration_s", defaults.get("minimum_shot_duration_s", 1.2)),
        1.2,
    )
    transition_duration = coerce_float(
        design.get("transition_duration_s", defaults.get("transition_duration_s", 0.4)),
        0.4,
    )

    zones_payload = design.get("zones", [])
    if not isinstance(zones_payload, list):
        raise ValueError("planting design zones must be a list")
    map_ids = _zone_map_ids(design, design_path, zone_map_override)
    referenced_species: set[str] = set()
    zones: list[ZoneDesign] = []
    design_zone_ids: set[str] = set()

    for zone_index, raw_zone in enumerate(zones_payload):
        if not isinstance(raw_zone, dict):
            continue
        zone_id = str(raw_zone.get("zone_id", raw_zone.get("id", f"Z{zone_index + 1:02d}")))
        design_zone_ids.add(zone_id)
        name = str(raw_zone.get("name", zone_id))
        if map_ids and zone_id not in map_ids:
            issues.append(
                _issue(
                    "D_ZONE_NOT_IN_MAP",
                    f"zone {zone_id} is not present in the zone map",
                    zone_id=zone_id,
                )
            )
        limit = coerce_float(
            raw_zone.get(
                "total_duration_limit_s",
                raw_zone.get("duration_limit_s", raw_zone.get("max_duration_s")),
            ),
            float(default_limit or 20.0),
        )
        min_shot = coerce_float(
            raw_zone.get(
                "min_shot_duration_s",
                raw_zone.get("minimum_shot_duration_s"),
            ),
            float(default_min_shot or 1.2),
        )
        preferred = raw_zone.get("preferred_time_slots", [])
        preferred_slots = tuple(
            " ".join(str(item).lower().split())
            for item in preferred
            if str(item).strip()
        ) if isinstance(preferred, list) else ()

        requirements: list[Requirement] = []
        unresolved_requirements: list[dict[str, Any]] = []
        explicit_requirements = raw_zone.get("requirements")
        if isinstance(explicit_requirements, list) and explicit_requirements:
            raw_requirements = []
            for item in explicit_requirements:
                if not isinstance(item, dict):
                    continue
                tier_value = item.get("tier", item.get("season_tier"))
                raw_requirements.append(
                    {
                        "species": item.get("species", item.get("plant_species")),
                        "tiers": [tier_value] if tier_value else None,
                    }
                )
        else:
            raw_requirements = _zone_plant_specs(raw_zone)

        for spec in raw_requirements:
            species = normalize_species(str(spec.get("species", "")))
            if not species:
                continue
            referenced_species.add(species)
            requested_tiers = spec.get("tiers")
            available_tiers = sorted(
                (
                    entry["tier"]
                    for (entry_species, _), entry in rotation_index.items()
                    if entry_species == species
                ),
                key=lambda tier: (tier_rank.get(tier, 10**6), tier),
            )
            if not available_tiers:
                unresolved_requirements.append(
                    {
                        "species": species,
                        "tier": None,
                        "reason": "D_SPECIES_MISSING_IN_ROTATION",
                    }
                )
                issues.append(
                    _issue(
                        "D_SPECIES_MISSING_IN_ROTATION",
                        f"species {species} is referenced by {zone_id} but absent from rotation {rotation_version}",
                        zone_id=zone_id,
                        species=species,
                    )
                )
                continue
            if requested_tiers is None:
                tiers = available_tiers
            else:
                tiers = [str(tier).strip() for tier in requested_tiers if str(tier).strip()]
            for tier in tiers:
                entry = rotation_index.get((species, tier))
                if entry is None:
                    unresolved_requirements.append(
                        {
                            "species": species,
                            "tier": tier,
                            "reason": "D_TIER_NOT_IN_ROTATION",
                        }
                    )
                    issues.append(
                        _issue(
                            "D_TIER_NOT_IN_ROTATION",
                            f"{zone_id} requests {species}/{tier}, but rotation {rotation_version} has no such tier",
                            zone_id=zone_id,
                            species=species,
                            tier=tier,
                        )
                    )
                    continue
                requirement_id = (
                    f"{zone_id}:{entry['entry_id']}"
                    if "requirements" not in raw_zone
                    else f"{zone_id}:{entry['entry_id']}"
                )
                requirements.append(
                    Requirement(
                        requirement_id=requirement_id,
                        zone_id=zone_id,
                        tier=tier,
                        species=species,
                        priority=int(entry["priority"]),
                        min_shots=int(entry["min_shots"]),
                        target_duration_s=float(entry["target_duration_s"]),
                        rotation_entry_id=str(entry["entry_id"]),
                    )
                )

        requirements.sort(
            key=lambda requirement: (
                tier_rank.get(requirement.tier, 10**6),
                requirement.priority,
                requirement.species,
                requirement.requirement_id,
            )
        )
        zones.append(
            ZoneDesign(
                zone_id=zone_id,
                name=name,
                total_duration_limit_s=round_number(float(limit or 20.0)),
                min_shot_duration_s=round_number(float(min_shot or 1.2)),
                preferred_time_slots=preferred_slots,
                requirements=requirements,
                unresolved_requirements=unresolved_requirements,
                map_data=raw_zone,
            )
        )

    if map_ids:
        for zone_id in sorted(map_ids.difference(design_zone_ids)):
            issues.append(
                _issue(
                    "D_ZONE_UNUSED_IN_MAP",
                    f"zone map contains {zone_id}, which is not referenced by the planting list",
                    zone_id=zone_id,
                    severity="warning",
                )
            )
    for species in sorted(set(entry["species"] for entry in rotation_entries).difference(referenced_species)):
        issues.append(
            _issue(
                "D_ROTATION_SPECIES_UNUSED",
                f"rotation species {species} is not referenced by any zone",
                species=species,
                severity="warning",
            )
        )

    zones.sort(key=lambda zone: zone.zone_id)
    issues.sort(key=lambda item: (item["severity"] != "error", item["code"], item["zone_id"] or "", item["species"] or "", item["tier"] or ""))
    rotation_snapshot = {
        "rotation_version": rotation_version,
        "tier_order": list(tier_order),
        "entries": [
            {
                "entry_id": entry["entry_id"],
                "species": entry["species"],
                "tier": entry["tier"],
                "priority": entry["priority"],
                "min_shots": entry["min_shots"],
                "target_duration_s": entry["target_duration_s"],
            }
            for entry in rotation_entries
        ],
        "sha256": stable_hash(read_json(rotation_path), length=64),
    }
    return DesignBundle(
        design_id=str(design.get("design_id", design_path.stem)),
        design_version=str(design.get("design_version", design.get("version", "design-v1"))),
        rotation_version=rotation_version,
        tier_order=tier_order,
        zones=zones,
        rotation_entries=rotation_snapshot["entries"],
        issues=issues,
        transition_duration_s=round_number(float(transition_duration or 0.4)),
        source_paths={
            "design": str(design_path),
            "rotation": str(rotation_path),
            "zone_map": str(zone_map_override) if zone_map_override else str(design.get("zone_map_path", "")),
        },
    )


def requirement_digest(zone: ZoneDesign) -> str:
    return stable_hash([requirement.signature() for requirement in zone.requirements], length=32)


def design_digest(bundle: DesignBundle) -> str:
    payload = {
        "design_id": bundle.design_id,
        "design_version": bundle.design_version,
        "rotation_version": bundle.rotation_version,
        "tier_order": list(bundle.tier_order),
        "zones": [zone.signature() for zone in bundle.zones],
    }
    return stable_hash(payload, length=64)
