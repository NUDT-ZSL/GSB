"""Plan loading and path resolution."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class PlanError(RuntimeError):
    """Raised when ``plan.json`` is missing or malformed."""


@dataclass(frozen=True)
class Plan:
    raw: dict[str, Any]
    path: Path
    root: Path

    @property
    def seed(self) -> int:
        return int(self.raw["seed"])

    @property
    def logical_step(self) -> int:
        return int(self.raw.get("logical_step", 1))

    @property
    def paths(self) -> dict[str, str]:
        return dict(self.raw.get("paths", {}))

    def resolve(self, key: str) -> Path:
        value = self.paths.get(key)
        if not value:
            raise PlanError(f"plan.json 缺少 paths.{key} 声明")
        candidate = Path(value)
        return candidate if candidate.is_absolute() else (self.root / candidate)

    @property
    def output_dir(self) -> Path:
        return self.resolve("output_dir")

    @property
    def candidate_groups(self) -> list[dict[str, Any]]:
        sequences = self.raw.get("candidate_sequences", {})
        groups = sequences.get("groups", [])
        if not isinstance(groups, list) or len(groups) != 2:
            raise PlanError("plan.json 必须在 candidate_sequences.groups 中声明两组候选序列")
        return groups

    def event_rank(self, kind: str) -> int:
        order = self.raw.get("event_order", [])
        for entry in order:
            if entry.get("kind") == kind:
                return int(entry["rank"])
        return len(order)

    def scoring(self) -> dict[str, Any]:
        return dict(self.raw.get("scoring", {}))


def load_plan(plan_path: str | Path | None = None) -> Plan:
    """Load ``plan.json``.

    With no explicit path the loader walks from the current working directory
    up to the first ``plan.json`` so the command works from subdirectories.
    """
    if plan_path is None:
        cwd = Path.cwd()
        for directory in (cwd, *cwd.parents):
            candidate = directory / "plan.json"
            if candidate.is_file():
                plan_path = candidate
                break
        if plan_path is None:
            raise PlanError("未找到 plan.json（请在工作区根目录运行 python3 -m port_drill）")
    plan_path = Path(plan_path).resolve()
    try:
        raw = json.loads(plan_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PlanError(f"plan.json 不是合法 JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise PlanError("plan.json 顶层必须是对象")
    for required in ("seed", "logical_step", "paths", "candidate_sequences", "scoring"):
        if required not in raw:
            raise PlanError(f"plan.json 缺少必填字段: {required}")
    return Plan(raw=raw, path=plan_path, root=plan_path.parent)


def load_json(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"输入文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 解析失败 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"输入文件顶层必须是对象: {path}")
    return data


def write_json(path: str | Path, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return path
