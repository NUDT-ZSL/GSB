from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .features import FEATURE_NAMES, changed_features, feature_spec_hash
from .util import parse_datetime, sha256_json


@dataclass(frozen=True)
class CalibrationVersion:
    version_id: str
    effective_at: str
    order: int
    scope_mode: str
    scope_workpiece_ids: tuple[str, ...]
    feature_specs: Mapping[str, Mapping[str, Any]]
    note: str

    def applies_to(self, workpiece_id: str) -> bool:
        if self.scope_mode == "all":
            return True
        if self.scope_mode == "selected_workpieces":
            return workpiece_id in self.scope_workpiece_ids
        raise ValueError(f"unsupported scope mode: {self.scope_mode}")

    def dependency_hash(self, feature_name: str) -> str:
        return feature_spec_hash(self.feature_specs[feature_name])

    def to_row(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id,
            "effective_at": self.effective_at,
            "order": self.order,
            "scope_mode": self.scope_mode,
            "scope_workpiece_ids": list(self.scope_workpiece_ids),
            "feature_specs": dict(self.feature_specs),
            "note": self.note,
            "spec_hash": sha256_json(self.feature_specs),
        }


class CalibrationRegistry:
    def __init__(self, versions: Iterable[Mapping[str, Any]]):
        parsed: list[CalibrationVersion] = []
        seen: set[str] = set()
        for raw in versions:
            version_id = str(raw["version_id"])
            if version_id in seen:
                raise ValueError(f"duplicate calibration version_id: {version_id}")
            seen.add(version_id)
            scope = raw.get("scope", {})
            mode = str(scope.get("mode", "all"))
            workpiece_ids = tuple(sorted(str(item) for item in scope.get("workpiece_ids", [])))
            specs = raw.get("feature_specs", {})
            missing = [name for name in FEATURE_NAMES if name not in specs]
            if missing:
                raise ValueError(f"{version_id} is missing feature specs: {missing}")
            parsed.append(
                CalibrationVersion(
                    version_id=version_id,
                    effective_at=str(raw["effective_at"]),
                    order=int(raw.get("order", 0)),
                    scope_mode=mode,
                    scope_workpiece_ids=workpiece_ids,
                    feature_specs=specs,
                    note=str(raw.get("note", "")),
                )
            )
        self.versions = sorted(parsed, key=lambda item: (parse_datetime(item.effective_at), item.order, item.version_id))
        if not self.versions:
            raise ValueError("calibration version table is empty")

    def active_at(self, workpiece_id: str, timestamp: str) -> CalibrationVersion:
        timestamp_value = parse_datetime(timestamp)
        applicable = [
            version
            for version in self.versions
            if version.applies_to(workpiece_id)
            and parse_datetime(version.effective_at) <= timestamp_value
        ]
        if not applicable:
            raise ValueError(f"no calibration version active for {workpiece_id} at {timestamp}")
        return applicable[-1]

    def latest(self, workpiece_id: str, analysis_at: str | None = None) -> CalibrationVersion:
        timestamp_value = parse_datetime(analysis_at) if analysis_at else None
        applicable = [
            version
            for version in self.versions
            if version.applies_to(workpiece_id)
            and (timestamp_value is None or parse_datetime(version.effective_at) <= timestamp_value)
        ]
        if not applicable:
            raise ValueError(f"no calibration version applicable to {workpiece_id}")
        return applicable[-1]

    def active_versions(self, workpiece_ids: Iterable[str], analysis_at: str | None = None) -> dict[str, CalibrationVersion]:
        return {
            workpiece_id: self.latest(workpiece_id, analysis_at)
            for workpiece_id in sorted(workpiece_ids)
        }

    def get(self, version_id: str) -> CalibrationVersion:
        for version in self.versions:
            if version.version_id == version_id:
                return version
        raise KeyError(version_id)

    def version_set_hash(self) -> str:
        return sha256_json([version.to_row() for version in self.versions])

    def dependency_changes(
        self,
        from_version_id: str,
        to_version_id: str,
    ) -> dict[str, list[str]]:
        return changed_features(
            self.get(from_version_id).feature_specs,
            self.get(to_version_id).feature_specs,
        )

    def to_rows(self) -> list[dict[str, Any]]:
        return [version.to_row() for version in self.versions]


def load_registry(path_or_data: str | Path | Mapping[str, Any] | Iterable[Mapping[str, Any]]) -> CalibrationRegistry:
    if isinstance(path_or_data, (str, Path)):
        from .util import read_json

        path_or_data = read_json(path_or_data)
    if isinstance(path_or_data, Mapping):
        path_or_data = path_or_data.get("versions", path_or_data)
    return CalibrationRegistry(path_or_data)

