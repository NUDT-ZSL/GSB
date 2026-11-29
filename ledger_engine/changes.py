"""Idempotent local changes and full-rebuild verification."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from .analysis import analyze_ledger
from .model import ValidationError, parse_ledger


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _signature(change: Mapping[str, Any]) -> str:
    return _canonical_json(dict(change))


def _records(raw: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    value = raw.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, Mapping) for item in value):
        raise ValidationError(f"{key} must be a list of objects")
    return [copy.deepcopy(dict(item)) for item in value]


def _find(records: list[dict[str, Any]], key: str, identifier: str) -> int | None:
    for index, record in enumerate(records):
        if record.get(key) == identifier:
            return index
    return None


def _change_identifier(change: Mapping[str, Any]) -> str:
    value = change.get("change_id")
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("change_id must be a non-empty string")
    return value.strip()


def _require_identifier(change: Mapping[str, Any], field_name: str) -> str:
    value = change.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"change requires {field_name}")
    return value.strip()


def _set_fields(
    record: dict[str, Any],
    change: Mapping[str, Any],
    *,
    forbidden: tuple[str, ...] = (),
) -> None:
    values = change.get("set", {})
    if not isinstance(values, Mapping):
        raise ValidationError("change.set must be an object")
    unset = change.get("unset", [])
    if not isinstance(unset, list) or any(not isinstance(key, str) for key in unset):
        raise ValidationError("change.unset must be a list of strings")
    for key in values:
        if key in forbidden:
            raise ValidationError(f"change may not modify immutable field {key!r}")
    for key in unset:
        if key in forbidden:
            raise ValidationError(f"change may not unset immutable field {key!r}")
    for key, value in values.items():
        record[key] = copy.deepcopy(value)
    for key in unset:
        record.pop(key, None)


def _apply_one(raw: dict[str, Any], change: Mapping[str, Any]) -> None:
    change_type = change.get("type")
    if change_type == "update_grid":
        grid_id = _require_identifier(change, "grid_id")
        grids = _records(raw, "road_grids")
        index = _find(grids, "grid_id", grid_id)
        if index is None:
            raise ValidationError(f"update_grid references unknown grid {grid_id!r}")
        _set_fields(grids[index], change, forbidden=("grid_id",))
        raw["road_grids"] = grids
        return

    if change_type == "update_facility":
        facility_id = _require_identifier(change, "facility_id")
        facilities = _records(raw, "facilities")
        index = _find(facilities, "facility_id", facility_id)
        if index is None:
            raise ValidationError(f"update_facility references unknown facility {facility_id!r}")
        _set_fields(facilities[index], change, forbidden=("facility_id",))
        raw["facilities"] = facilities
        return

    if change_type in ("update_dispatch", "upsert_dispatch", "delete_dispatch"):
        dispatches = _records(raw, "dispatches")
        if change_type == "upsert_dispatch":
            record = change.get("record")
            if not isinstance(record, Mapping):
                raise ValidationError("upsert_dispatch requires a record object")
            record_copy = copy.deepcopy(dict(record))
            dispatch_id = _require_identifier(record_copy, "dispatch_id")
            index = _find(dispatches, "dispatch_id", dispatch_id)
            if index is None:
                dispatches.append(record_copy)
            else:
                dispatches[index] = record_copy
        else:
            dispatch_id = _require_identifier(change, "dispatch_id")
            index = _find(dispatches, "dispatch_id", dispatch_id)
            if index is None:
                if change_type == "delete_dispatch":
                    raw["dispatches"] = dispatches
                    return
                raise ValidationError(
                    f"update_dispatch references unknown dispatch {dispatch_id!r}"
                )
            if change_type == "delete_dispatch":
                dispatches.pop(index)
            else:
                _set_fields(dispatches[index], change, forbidden=("dispatch_id",))
        raw["dispatches"] = dispatches
        return

    if change_type in ("update_disposal", "upsert_disposal", "delete_disposal"):
        disposals = _records(raw, "disposals")
        if change_type == "upsert_disposal":
            record = change.get("record")
            if not isinstance(record, Mapping):
                raise ValidationError("upsert_disposal requires a record object")
            record_copy = copy.deepcopy(dict(record))
            disposal_id = _require_identifier(record_copy, "disposal_id")
            index = _find(disposals, "disposal_id", disposal_id)
            if index is None:
                disposals.append(record_copy)
            else:
                disposals[index] = record_copy
        else:
            disposal_id = _require_identifier(change, "disposal_id")
            index = _find(disposals, "disposal_id", disposal_id)
            if index is None:
                if change_type == "delete_disposal":
                    raw["disposals"] = disposals
                    return
                raise ValidationError(
                    f"update_disposal references unknown disposal {disposal_id!r}"
                )
            if change_type == "delete_disposal":
                disposals.pop(index)
            else:
                _set_fields(disposals[index], change, forbidden=("disposal_id",))
        raw["disposals"] = disposals
        return

    if change_type == "update_policy":
        policy = raw.get("policy")
        if not isinstance(policy, Mapping):
            raise ValidationError("update_policy requires an existing policy object")
        updated = copy.deepcopy(dict(policy))
        _set_fields(updated, change)
        raw["policy"] = updated
        return

    raise ValidationError(f"unsupported change type {change_type!r}")


def _grid_and_district(
    raw: Mapping[str, Any],
    grid_id: str | None,
) -> tuple[str | None, str | None]:
    if not grid_id:
        return None, None
    for grid in raw.get("road_grids", []):
        if grid.get("grid_id") == grid_id:
            district_id = grid.get("district_id")
            return grid_id, district_id if isinstance(district_id, str) else None
    return grid_id, None


def _report_effective_grid(raw: Mapping[str, Any], report_id: str | None) -> str | None:
    if not report_id:
        return None
    facilities = {
        row.get("facility_id"): row for row in raw.get("facilities", [])
    }
    grid_ids = {
        row.get("grid_id"): row for row in raw.get("road_grids", [])
    }
    for report in raw.get("reports", []):
        if report.get("report_id") != report_id:
            continue
        facility = facilities.get(report.get("facility_id"))
        if (
            facility is not None
            and facility.get("grid_id") in grid_ids
            and report.get("reported_grid_id") == facility.get("grid_id")
        ):
            return facility["grid_id"]
        return None
    return None


def _dispatch_effective_grid(raw: Mapping[str, Any], dispatch_id: str | None) -> str | None:
    if not dispatch_id:
        return None
    for dispatch in raw.get("dispatches", []):
        if dispatch.get("dispatch_id") == dispatch_id:
            report_grid = _report_effective_grid(raw, dispatch.get("report_id"))
            if report_grid is not None:
                return report_grid
            declared = dispatch.get("grid_id")
            return declared if isinstance(declared, str) else None
    return None


def _disposal_effective_grid(raw: Mapping[str, Any], disposal_id: str | None) -> str | None:
    if not disposal_id:
        return None
    for disposal in raw.get("disposals", []):
        if disposal.get("disposal_id") == disposal_id:
            dispatch_grid = _dispatch_effective_grid(raw, disposal.get("dispatch_id"))
            if dispatch_grid is not None:
                return dispatch_grid
            declared = disposal.get("grid_id")
            return declared if isinstance(declared, str) else None
    return None


def _affected_scopes(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    change: Mapping[str, Any],
) -> tuple[set[str], set[str], set[str], set[str]]:
    grid_ids: set[str] = set()
    district_ids: set[str] = set()
    facility_ids: set[str] = set()
    report_ids: set[str] = set()
    change_type = change.get("type")

    if change_type == "update_grid":
        grid_id = str(change.get("grid_id"))
        grid_ids.add(grid_id)
        for snapshot in (before, after):
            _, district_id = _grid_and_district(snapshot, grid_id)
            if district_id:
                district_ids.add(district_id)

    elif change_type == "update_facility":
        facility_id = str(change.get("facility_id"))
        facility_ids.add(facility_id)
        for snapshot in (before, after):
            facility = next(
                (
                    row
                    for row in snapshot.get("facilities", [])
                    if row.get("facility_id") == facility_id
                ),
                None,
            )
            if facility is not None:
                old_grid_id, district_id = _grid_and_district(
                    snapshot, facility.get("grid_id")
                )
                if old_grid_id:
                    grid_ids.add(old_grid_id)
                if district_id:
                    district_ids.add(district_id)
            for report in snapshot.get("reports", []):
                if report.get("facility_id") == facility_id:
                    report_ids.add(str(report.get("report_id")))

    elif change_type in ("update_dispatch", "upsert_dispatch", "delete_dispatch"):
        if change_type == "upsert_dispatch":
            record = change.get("record", {})
            dispatch_id = record.get("dispatch_id")
        else:
            dispatch_id = change.get("dispatch_id")
        for snapshot in (before, after):
            grid_id = _dispatch_effective_grid(snapshot, dispatch_id)
            if grid_id:
                grid_ids.add(grid_id)
                _, district_id = _grid_and_district(snapshot, grid_id)
                if district_id:
                    district_ids.add(district_id)
            dispatch = next(
                (
                    row
                    for row in snapshot.get("dispatches", [])
                    if row.get("dispatch_id") == dispatch_id
                ),
                None,
            )
            if dispatch is not None and dispatch.get("report_id"):
                report_ids.add(str(dispatch["report_id"]))

    elif change_type in ("update_disposal", "upsert_disposal", "delete_disposal"):
        if change_type == "upsert_disposal":
            record = change.get("record", {})
            disposal_id = record.get("disposal_id")
        else:
            disposal_id = change.get("disposal_id")
        for snapshot in (before, after):
            grid_id = _disposal_effective_grid(snapshot, disposal_id)
            if grid_id:
                grid_ids.add(grid_id)
                _, district_id = _grid_and_district(snapshot, grid_id)
                if district_id:
                    district_ids.add(district_id)
            disposal = next(
                (
                    row
                    for row in snapshot.get("disposals", [])
                    if row.get("disposal_id") == disposal_id
                ),
                None,
            )
            if disposal is not None:
                dispatch_grid = _dispatch_effective_grid(snapshot, disposal.get("dispatch_id"))
                if dispatch_grid:
                    grid_ids.add(dispatch_grid)
                dispatch = next(
                    (
                        row
                        for row in snapshot.get("dispatches", [])
                        if row.get("dispatch_id") == disposal.get("dispatch_id")
                    ),
                    None,
                )
                if dispatch is not None and dispatch.get("report_id"):
                    report_ids.add(str(dispatch["report_id"]))

    elif change_type == "update_policy":
        for grid in after.get("road_grids", []):
            grid_id = grid.get("grid_id")
            if isinstance(grid_id, str):
                grid_ids.add(grid_id)
            district_id = grid.get("district_id")
            if isinstance(district_id, str):
                district_ids.add(district_id)

    return grid_ids, district_ids, facility_ids, report_ids


def apply_changes(
    base_raw: Mapping[str, Any],
    changes: list[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply declarative changes and return the snapshot plus an application log."""

    current = copy.deepcopy(dict(base_raw))
    current.pop("changes", None)
    current.pop("sample_manifest", None)
    accepted_by_id: dict[str, tuple[str, Mapping[str, Any]]] = {}
    log: list[dict[str, Any]] = []

    for change in changes:
        change_id = _change_identifier(change)
        signature = _signature(change)
        if change_id in accepted_by_id:
            previous_signature, previous_change = accepted_by_id[change_id]
            if previous_signature != signature:
                raise ValidationError(
                    f"change_id {change_id!r} was reused with a different payload"
                )
            log.append(
                {
                    "change_id": change_id,
                    "status": "replayed",
                    "type": previous_change.get("type"),
                }
            )
            continue

        before = copy.deepcopy(current)
        _apply_one(current, change)
        grid_ids, district_ids, facility_ids, report_ids = _affected_scopes(
            before, current, change
        )
        accepted_by_id[change_id] = (signature, copy.deepcopy(dict(change)))
        log.append(
            {
                "change_id": change_id,
                "status": "applied",
                "type": change.get("type"),
                "affected_grid_ids": sorted(grid_ids),
                "affected_district_ids": sorted(district_ids),
                "affected_facility_ids": sorted(facility_ids),
                "affected_report_ids": sorted(report_ids),
            }
        )

    return current, log


@dataclass
class ChangeResult:
    change_id: str
    status: str
    change_type: str | None
    affected_grid_ids: tuple[str, ...]
    affected_district_ids: tuple[str, ...]
    affected_facility_ids: tuple[str, ...]
    affected_report_ids: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "status": self.status,
            "type": self.change_type,
            "affected_grid_ids": list(self.affected_grid_ids),
            "affected_district_ids": list(self.affected_district_ids),
            "affected_facility_ids": list(self.affected_facility_ids),
            "affected_report_ids": list(self.affected_report_ids),
        }


@dataclass
class IncrementalLedger:
    """Keep a base snapshot and apply local changes without accumulating replays."""

    base_raw: Mapping[str, Any]
    _raw: dict[str, Any] = field(init=False, repr=False)
    _changes_by_id: dict[str, tuple[str, Mapping[str, Any]]] = field(
        init=False, repr=False, default_factory=dict
    )
    _accepted_changes: list[Mapping[str, Any]] = field(
        init=False, repr=False, default_factory=list
    )
    analysis: dict[str, Any] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._raw = copy.deepcopy(dict(self.base_raw))
        self._raw.pop("changes", None)
        self._raw.pop("sample_manifest", None)
        self.analysis = analyze_ledger(parse_ledger(self._raw))

    @property
    def raw(self) -> dict[str, Any]:
        return copy.deepcopy(self._raw)

    @property
    def accepted_change_count(self) -> int:
        return len(self._accepted_changes)

    def apply_change(self, change: Mapping[str, Any]) -> ChangeResult:
        change_id = _change_identifier(change)
        signature = _signature(change)
        if change_id in self._changes_by_id:
            previous_signature, previous_change = self._changes_by_id[change_id]
            if previous_signature != signature:
                raise ValidationError(
                    f"change_id {change_id!r} was reused with a different payload"
                )
            return ChangeResult(
                change_id=change_id,
                status="replayed",
                change_type=previous_change.get("type"),
                affected_grid_ids=(),
                affected_district_ids=(),
                affected_facility_ids=(),
                affected_report_ids=(),
            )

        before = copy.deepcopy(self._raw)
        candidate = copy.deepcopy(self._raw)
        _apply_one(candidate, change)
        # Parse before publishing so an invalid local change leaves the session intact.
        parse_ledger(candidate)
        grid_ids, district_ids, facility_ids, report_ids = _affected_scopes(
            before, candidate, change
        )
        self._raw = candidate
        self._changes_by_id[change_id] = (signature, copy.deepcopy(dict(change)))
        self._accepted_changes.append(copy.deepcopy(dict(change)))
        self.analysis = analyze_ledger(parse_ledger(self._raw))
        return ChangeResult(
            change_id=change_id,
            status="applied",
            change_type=change.get("type"),
            affected_grid_ids=tuple(sorted(grid_ids)),
            affected_district_ids=tuple(sorted(district_ids)),
            affected_facility_ids=tuple(sorted(facility_ids)),
            affected_report_ids=tuple(sorted(report_ids)),
        )

    def apply_many(self, changes: list[Mapping[str, Any]]) -> list[ChangeResult]:
        return [self.apply_change(change) for change in changes]

    def full_rebuild(self) -> tuple[dict[str, Any], dict[str, Any]]:
        rebuilt_raw, rebuild_log = apply_changes(self.base_raw, self._accepted_changes)
        return rebuilt_raw, analyze_ledger(parse_ledger(rebuilt_raw))

    def verify_against_full_rebuild(self) -> dict[str, Any]:
        rebuilt_raw, rebuilt_analysis = self.full_rebuild()
        snapshots_equal = _canonical_json(self._raw) == _canonical_json(rebuilt_raw)
        section_names = sorted(rebuilt_analysis)
        section_equal = {
            name: _canonical_json(self.analysis.get(name))
            == _canonical_json(rebuilt_analysis.get(name))
            for name in section_names
        }
        incremental_text = _canonical_json(self.analysis)
        rebuilt_text = _canonical_json(rebuilt_analysis)
        result = {
            "identical": snapshots_equal and all(section_equal.values()),
            "snapshot_identical": snapshots_equal,
            "sections_identical": section_equal,
            "mismatch_sections": [
                name for name, equal in section_equal.items() if not equal
            ],
            "incremental_sha256": hashlib.sha256(incremental_text.encode("utf-8")).hexdigest(),
            "full_rebuild_sha256": hashlib.sha256(rebuilt_text.encode("utf-8")).hexdigest(),
            "accepted_change_count": self.accepted_change_count,
            "change_ids": [change_id for change_id, _ in self._changes_by_id.items()],
        }
        if not result["identical"]:
            raise AssertionError(f"incremental result differs from full rebuild: {result}")
        return result

    def verify_replay_does_not_stack(self) -> dict[str, Any]:
        before = _canonical_json(self._raw)
        results = [
            self.apply_change(change).as_dict() for change in self._accepted_changes
        ]
        after = _canonical_json(self._raw)
        return {
            "idempotent": before == after,
            "replayed_change_count": sum(
                1 for result in results if result["status"] == "replayed"
            ),
            "results": results,
        }
