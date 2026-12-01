from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import BusinessError, read_json

TIERS = ("edge", "regional", "archive")
TIER_LABELS_ZH = {
    "edge": "边缘缓存",
    "regional": "区域存储",
    "archive": "冷归档",
}
DOWNSTREAM_TIER = {
    "edge": "regional",
    "regional": "archive",
}

DAY_MS = 24 * 60 * 60 * 1000
MIB = 1024 * 1024
DEFAULT_SEED = 20261202
# 2026-12-02T00:00:00+08:00, a fixed logical statistics cutoff.
DEFAULT_CUTOFF_MS = 1_796_140_800_000


def default_config(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "generator_profile": "cultural-route-migration-v1",
        "seed": int(seed),
        "stats_cutoff_ms": DEFAULT_CUTOFF_MS,
        "history_window_ms": 14 * DAY_MS,
        "decay_base": 2,
        "decay_window_ms": DAY_MS,
        "heat_score_precision": 6,
        "heat_threshold": 18,
        "batch_bandwidth_bytes": 48 * MIB,
        "tight_headroom_bytes": 16 * MIB,
        "capacity_limits_bytes": {
            "edge": 128 * MIB,
            "regional": 512 * MIB,
            "archive": 2048 * MIB,
        },
        "regions": ["east", "south", "west", "north", "central"],
        "region_labels_zh": {
            "east": "华东",
            "south": "华南",
            "west": "西部",
            "north": "华北",
            "central": "华中",
        },
    }


class Workspace:
    def __init__(self, data_dir: str | Path = "data"):
        self.data_dir = Path(data_dir)
        self.input_dir = self.data_dir / "input"
        self.state_dir = self.data_dir / "state"
        self.output_dir = self.data_dir / "output"
        self.config_path = self.input_dir / "config.json"
        self.resources_path = self.input_dir / "resources.json"
        self.events_path = self.input_dir / "events.jsonl"
        self.manifest_path = self.input_dir / "generator_manifest.json"
        self.heat_path = self.output_dir / "heat_ranking.json"
        self.heat_csv_path = self.output_dir / "heat_ranking.csv"
        self.capacity_path = self.output_dir / "capacity_report.json"
        self.candidates_path = self.output_dir / "eviction_candidates.json"
        self.candidates_csv_path = self.output_dir / "eviction_candidates.csv"
        self.recalls_path = self.output_dir / "recall_records.json"
        self.recalls_csv_path = self.output_dir / "recall_records.csv"
        self.plan_path = self.output_dir / "batch_plan.json"
        self.plan_csv_path = self.output_dir / "batch_plan.csv"
        self.batch_items_csv_path = self.output_dir / "batch_items.csv"
        self.report_path = self.output_dir / "migration_report.json"
        self.report_md_path = self.output_dir / "migration_report.md"
        self.reconciliation_path = self.output_dir / "reconciliation.json"
        self.run_summary_path = self.output_dir / "run_summary.json"
        self.state_path = self.state_dir / "migration_state.json"
        self.execution_log_path = self.state_dir / "batch_execution.jsonl"
        self.layer_snapshot_path = self.state_dir / "resource_layer_snapshot.json"
        self.ledger_snapshot_path = self.state_dir / "capacity_ledger.json"

    def ensure_dirs(self) -> "Workspace":
        self.input_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        return self


def load_config(workspace: Workspace) -> dict[str, Any]:
    if not workspace.config_path.exists():
        raise BusinessError(
            "E_INPUT_CONFIG",
            "缺少配置文件，请先运行 python3 main.py generate",
            {"path": str(workspace.config_path)},
        )
    config = read_json(workspace.config_path)
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    required = [
        "seed",
        "stats_cutoff_ms",
        "history_window_ms",
        "decay_base",
        "decay_window_ms",
        "heat_threshold",
        "batch_bandwidth_bytes",
        "capacity_limits_bytes",
    ]
    missing = [key for key in required if key not in config]
    if missing:
        raise BusinessError("E_INPUT_CONFIG", "配置缺少字段", {"missing": missing})
    if not isinstance(config["seed"], int) or isinstance(config["seed"], bool):
        raise BusinessError("E_INPUT_CONFIG", "seed 必须是整数")
    if not isinstance(config["decay_base"], int) or isinstance(config["decay_base"], bool):
        raise BusinessError("E_INPUT_CONFIG", "decay_base 必须是固定整数")
    if config["decay_base"] <= 0:
        raise BusinessError("E_INPUT_CONFIG", "decay_base 必须为正整数")
    if config["decay_window_ms"] <= 0 or config["history_window_ms"] <= 0:
        raise BusinessError("E_INPUT_CONFIG", "时间窗口必须为正整数毫秒")
    if not isinstance(config["heat_threshold"], int) or isinstance(config["heat_threshold"], bool):
        raise BusinessError("E_INPUT_CONFIG", "heat_threshold 必须是固定整数")
    if config["batch_bandwidth_bytes"] <= 0:
        raise BusinessError("E_INPUT_CONFIG", "批次带宽预算必须为正整数")
    capacities = config["capacity_limits_bytes"]
    if set(capacities) != set(TIERS):
        raise BusinessError(
            "E_INPUT_CONFIG",
            "容量配置必须且只能包含 edge、regional、archive",
            {"tiers": list(capacities)},
        )
    for tier in TIERS:
        value = capacities[tier]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise BusinessError("E_INPUT_CONFIG", f"{tier} 容量上限必须为正整数")
