"""Local versioned snapshots and baseline diffing."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .config import dump_json


SNAPSHOT_FORMAT = "voicebalance-snapshot-v1"


def _cell_sort_key(row: dict[str, Any]) -> tuple[int, int]:
    return int(row["voice_id"]), int(row["bar_index"])


def build_snapshot(
    *,
    config: Any,
    bars: list[dict[str, Any]],
    gain_rows: list[dict[str, Any]],
    masking: dict[str, Any],
    jumps: list[dict[str, Any]],
    jump_summary: dict[str, Any],
    measurement_check: dict[str, Any],
    gained_pcm: dict[str, Any],
    effect_summary: dict[str, Any],
    version: int,
) -> dict[str, Any]:
    cells: list[dict[str, Any]] = []
    for row in gain_rows:
        cell = copy.deepcopy(row)
        cell["bar_index"] = int(row["bar_index"])
        cell["voice_id"] = int(row["voice_id"])
        cell["frame_count"] = int(row.get("frame_count", 0))
        cell.pop("true_loudness_db", None)
        cells.append(cell)
    cells.sort(key=_cell_sort_key)
    limits = [copy.deepcopy(row) for row in cells if row["limited"]]
    return {
        "format": SNAPSHOT_FORMAT,
        "version": int(version),
        "config_fingerprint": config.fingerprint(),
        "config_name": config.name,
        "sample_rate": config.sample_rate,
        "seed": config.seed,
        "total_samples": config.total_samples,
        "bars": copy.deepcopy(bars),
        "cells": cells,
        "limits": limits,
        "masking_summary": copy.deepcopy(masking["summary"]),
        "weak_coverage": copy.deepcopy(masking["coverage"]),
        "jumps": copy.deepcopy(jumps),
        "jump_summary": copy.deepcopy(jump_summary),
        "measurement_check": copy.deepcopy(measurement_check),
        "gained_pcm": copy.deepcopy(gained_pcm),
        "effect_summary": copy.deepcopy(effect_summary),
    }


class SnapshotStore:
    def __init__(self, output_dir: str | Path) -> None:
        self.output_dir = Path(output_dir)
        self.directory = self.output_dir / "snapshots"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.latest_path = self.directory / "latest.json"

    def list_versions(self) -> list[int]:
        versions: list[int] = []
        for path in self.directory.glob("snapshot_v*.json"):
            stem = path.stem
            try:
                versions.append(int(stem.split("_v")[1]))
            except (IndexError, ValueError):
                continue
        return sorted(versions)

    def load_latest(self) -> dict[str, Any] | None:
        if self.latest_path.exists():
            return json.loads(self.latest_path.read_text(encoding="utf-8"))
        versions = self.list_versions()
        if not versions:
            return None
        path = self.directory / f"snapshot_v{versions[-1]:04d}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def next_version(self, previous: dict[str, Any] | None) -> int:
        if previous is not None:
            return int(previous.get("version", 0)) + 1
        versions = self.list_versions()
        return 1 if not versions else versions[-1] + 1

    def save(self, snapshot_without_version: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
        previous = previous if previous is not None else self.load_latest()
        version = self.next_version(previous)
        snapshot = copy.deepcopy(snapshot_without_version)
        snapshot["version"] = version
        path = self.directory / f"snapshot_v{version:04d}.json"
        dump_json(path, snapshot)
        dump_json(self.latest_path, snapshot)
        dump_json(
            self.directory / "index.json",
            {
                "format": SNAPSHOT_FORMAT,
                "versions": self.list_versions(),
                "latest": version,
                "latest_path": str(path.relative_to(self.output_dir)),
            },
        )
        return snapshot


def diff_snapshots(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> dict[str, Any]:
    if previous is None:
        return {
            "has_baseline": False,
            "version_before": None,
            "version_after": current.get("version"),
            "version_changed": True,
            "config_changed": True,
            "config_changed_from": None,
            "config_changed_to": current.get("config_fingerprint"),
            "new_cells": [
                {
                    "voice_id": row["voice_id"],
                    "bar_index": row["bar_index"],
                }
                for row in current.get("cells", [])
            ],
            "removed_cells": [],
            "gain_changed_cells": [],
            "limit_status_changed_cells": [],
            "target_changed_cells": [],
            "changed_cells": [],
        }

    old_cells = {
        (int(row["voice_id"]), int(row["bar_index"])): row
        for row in previous.get("cells", [])
    }
    new_cells = {
        (int(row["voice_id"]), int(row["bar_index"])): row
        for row in current.get("cells", [])
    }
    keys = sorted(set(old_cells) | set(new_cells))
    new_keys = [key for key in keys if key not in old_cells]
    removed_keys = [key for key in keys if key not in new_cells]
    gain_changed: list[dict[str, Any]] = []
    limit_changed: list[dict[str, Any]] = []
    target_changed: list[dict[str, Any]] = []
    changed_keys: set[tuple[int, int]] = set()
    for key in keys:
        if key not in old_cells or key not in new_cells:
            continue
        old = old_cells[key]
        new = new_cells[key]
        identity = {"voice_id": key[0], "bar_index": key[1]}
        old_gain = float(old["applied_gain_db"])
        new_gain = float(new["applied_gain_db"])
        if abs(new_gain - old_gain) > 1e-9:
            gain_changed.append(
                {
                    **identity,
                    "before_db": old_gain,
                    "after_db": new_gain,
                    "delta_db": new_gain - old_gain,
                }
            )
            changed_keys.add(key)
        old_target = float(old["target_db"])
        new_target = float(new["target_db"])
        if abs(new_target - old_target) > 1e-9:
            target_changed.append(
                {
                    **identity,
                    "before_db": old_target,
                    "after_db": new_target,
                    "delta_db": new_target - old_target,
                }
            )
            changed_keys.add(key)
        old_status = {
            key_name: bool(old.get(key_name, False))
            for key_name in (
                "peak_limited",
                "max_gain_limited",
                "min_gain_limited",
                "dynamic_range_exceeded",
                "limited",
            )
        }
        new_status = {
            key_name: bool(new.get(key_name, False))
            for key_name in (
                "peak_limited",
                "max_gain_limited",
                "min_gain_limited",
                "dynamic_range_exceeded",
                "limited",
            )
        }
        if old_status != new_status:
            limit_changed.append(
                {
                    **identity,
                    "before": old_status,
                    "after": new_status,
                }
            )
            changed_keys.add(key)

    return {
        "has_baseline": True,
        "version_before": previous.get("version"),
        "version_after": current.get("version"),
        "version_changed": previous.get("version") != current.get("version"),
        "config_changed": previous.get("config_fingerprint")
        != current.get("config_fingerprint"),
        "config_changed_from": previous.get("config_fingerprint"),
        "config_changed_to": current.get("config_fingerprint"),
        "new_cells": [
            {"voice_id": key[0], "bar_index": key[1]} for key in new_keys
        ],
        "removed_cells": [
            {"voice_id": key[0], "bar_index": key[1]} for key in removed_keys
        ],
        "gain_changed_cells": gain_changed,
        "limit_status_changed_cells": limit_changed,
        "target_changed_cells": target_changed,
        "changed_cells": [
            {"voice_id": key[0], "bar_index": key[1]}
            for key in sorted(changed_keys)
        ],
    }
