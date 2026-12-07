"""Experiment configuration and deterministic path resolution."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class ExperimentConfig:
    config_path: Path
    raw: Mapping[str, Any]
    seed: int
    request_files: tuple[Path, ...]
    accounts_path: Path
    visibility_matrix_path: Path
    write_whitelist_path: Path
    database_path: Path
    report_path: Path
    decisions_path: Path
    violations_path: Path
    deliveries_path: Path
    teams: tuple[Mapping[str, Any], ...]
    team_count: int
    team_size: int
    violation_ratios: Mapping[str, float]
    request_count: int

    @property
    def config_hash(self) -> str:
        payload = json.dumps(
            self.raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @property
    def input_paths(self) -> tuple[Path, ...]:
        return (
            self.accounts_path,
            self.visibility_matrix_path,
            self.write_whitelist_path,
            *self.request_files,
        )

    def input_fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(str(self.seed).encode("ascii"))
        digest.update(b"\0")
        for path in self.input_paths:
            digest.update(path.name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
        return digest.hexdigest()


def _require_mapping(raw: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = raw.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"配置缺少对象字段: {key}")
    return value


def _resolve_path(config_dir: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = config_dir / path
    return path


def _request_paths(config_dir: Path, paths: Mapping[str, Any]) -> tuple[Path, ...]:
    raw_requests = paths.get("requests", paths.get("request_files"))
    if raw_requests is None:
        raise ValueError("配置缺少 paths.requests")
    if isinstance(raw_requests, str):
        values = (raw_requests,)
    elif isinstance(raw_requests, list) and all(
        isinstance(value, str) for value in raw_requests
    ):
        values = tuple(raw_requests)
    else:
        raise ValueError("paths.requests 必须为路径或路径列表")
    return tuple(_resolve_path(config_dir, value) for value in values)


def load_config(path: str | Path) -> ExperimentConfig:
    config_path = Path(path)
    if not config_path.is_file():
        raise FileNotFoundError(f"实验配置不存在: {config_path}")
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("实验配置必须是 JSON 对象")

    config_dir = config_path.parent
    paths = _require_mapping(raw, "paths")
    required_path_keys = (
        "accounts",
        "visibility_matrix",
        "write_whitelist",
        "database",
        "report",
        "decisions",
        "violations",
        "deliveries",
    )
    for key in required_path_keys:
        if key not in paths:
            raise ValueError(f"配置缺少 paths.{key}")

    seed = raw.get("seed")
    if not isinstance(seed, int):
        raise ValueError("配置 seed 必须为整数")
    teams_value = raw.get("teams", ())
    if not isinstance(teams_value, (list, tuple)):
        raise ValueError("配置 teams 必须为列表")
    teams = tuple(item for item in teams_value if isinstance(item, Mapping))
    violation_ratios = _require_mapping(raw, "violation_ratios")

    return ExperimentConfig(
        config_path=config_path,
        raw=raw,
        seed=seed,
        request_files=_request_paths(config_dir, paths),
        accounts_path=_resolve_path(config_dir, str(paths["accounts"])),
        visibility_matrix_path=_resolve_path(
            config_dir, str(paths["visibility_matrix"])
        ),
        write_whitelist_path=_resolve_path(
            config_dir, str(paths["write_whitelist"])
        ),
        database_path=_resolve_path(config_dir, str(paths["database"])),
        report_path=_resolve_path(config_dir, str(paths["report"])),
        decisions_path=_resolve_path(config_dir, str(paths["decisions"])),
        violations_path=_resolve_path(config_dir, str(paths["violations"])),
        deliveries_path=_resolve_path(config_dir, str(paths["deliveries"])),
        teams=teams,
        team_count=int(raw.get("team_count", len(teams))),
        team_size=int(raw.get("team_size", 1)),
        violation_ratios={
            str(key): float(value) for key, value in violation_ratios.items()
        },
        request_count=int(raw.get("request_count", 1)),
    )
