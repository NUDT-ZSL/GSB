from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .engine import Computation, ProjectEngine
from .errors import BusinessError
from .models import apply_path_changes, deep_merge, parse_project


def _flatten_changes(old: Any, new: Any, prefix: str = "") -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        changes: list[str] = []
        for key in sorted(set(old) | set(new)):
            path = f"{prefix}.{key}" if prefix else key
            if key not in old or key not in new:
                changes.append(path)
            else:
                changes.extend(_flatten_changes(old[key], new[key], path))
        return changes
    if isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            return [prefix]
        changes = []
        for index, (old_item, new_item) in enumerate(zip(old, new)):
            changes.extend(
                _flatten_changes(
                    old_item,
                    new_item,
                    f"{prefix}[{index}]",
                )
            )
        return changes
    if old != new:
        return [prefix]
    return []


@dataclass
class ProjectState:
    raw: dict[str, Any]
    engine: ProjectEngine


class ProjectService:
    def __init__(self, sample_path: str | Path):
        self.sample_path = Path(sample_path)
        self.states: dict[str, ProjectState] = {}
        self.load_sample()

    def load_sample(self) -> None:
        if not self.sample_path.exists():
            raise FileNotFoundError(f"sample project not found: {self.sample_path}")
        with self.sample_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        project = parse_project(payload)
        self.states[project.project_id] = ProjectState(
            raw=copy.deepcopy(payload),
            engine=ProjectEngine(project),
        )

    def list_projects(self) -> list[dict[str, Any]]:
        return [
            {
                "project_id": project_id,
                "revision": state.engine.revision,
                "title": state.engine.project.title,
                "result_source": state.engine.computation.result_source,
                "revision_fingerprint": state.engine.project.fingerprint(),
            }
            for project_id, state in sorted(self.states.items())
        ]

    def state(self, project_id: str) -> ProjectState:
        if project_id not in self.states:
            raise BusinessError(
                "PROJECT_NOT_FOUND",
                "project_id",
                f"工程 {project_id!r} 不存在",
                {"available_projects": sorted(self.states)},
            )
        return self.states[project_id]

    def project_summary(self, project_id: str) -> dict[str, Any]:
        state = self.state(project_id)
        project = state.engine.project
        computation = state.engine.computation
        return {
            "project": project.to_dict(),
            "project_id": project.project_id,
            "title": project.title,
            "revision": state.engine.revision,
            "revision_fingerprint": project.fingerprint(),
            "result_source": computation.result_source,
            "recompute": computation.recompute,
            "site_depth": project.site.total_depth,
            "layer_ids": [layer.id for layer in project.site.layers],
            "base_arrival": computation.base_arrival,
            "response_start_time": computation.structure.response_start_time,
            "alignment": {
                "onset_within_tolerance": computation.structure.onset_within_tolerance,
                "tolerance": project.time.alignment_tolerance,
                "offset": computation.structure.onset_offset,
            },
            "slice_sequence": {
                "display_order": [item.id for item in project.time.slices],
                "anomalies": list(project.time.sequence_anomalies),
            },
        }

    def apply_changes(
        self,
        project_id: str,
        *,
        changes: Sequence[Mapping[str, Any]] | None = None,
        patch: Mapping[str, Any] | None = None,
    ) -> Computation:
        state = self.state(project_id)
        if not changes and not patch:
            raise BusinessError(
                "PROJECT_CHANGE_EMPTY",
                "changes",
                "必须提供 changes 数组或 patch 对象",
            )
        old_raw = copy.deepcopy(state.raw)
        if changes:
            updated_raw = apply_path_changes(state.raw, changes)
            changed_fields = [str(change["path"]) for change in changes]
        else:
            assert patch is not None
            updated_raw = deep_merge(state.raw, patch)
            changed_fields = _flatten_changes(old_raw, updated_raw)

        candidate = parse_project(updated_raw)
        if candidate.project_id != project_id:
            raise BusinessError(
                "PROJECT_ID_IMMUTABLE",
                "project.project_id",
                "参数变更请求不得修改 project_id",
            )
        computation = state.engine.update(candidate, changed_fields=changed_fields)
        state.raw = updated_raw
        return computation

    def force_full(self, project_id: str) -> Computation:
        return self.state(project_id).engine.force_full()

    def verify(self, project_id: str) -> dict[str, Any]:
        return self.state(project_id).engine.verify_against_full()

