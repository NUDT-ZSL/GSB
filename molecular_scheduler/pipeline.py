from __future__ import annotations

from pathlib import Path
from typing import Any

from .engine import SchedulerConfig, run_schedule
from .normalize import Dataset, load_dataset, normalize_dataset
from .storage import save_run

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT_DIR = REPO_ROOT / "input"
DEFAULT_DB_PATH = REPO_ROOT / "scheduler_accounts.db"
DEFAULT_SNAPSHOT_PATH = REPO_ROOT / "snapshots" / "latest_schedule.json"


def run_dataset(
    dataset: Dataset,
    *,
    db_path: str | Path | None = DEFAULT_DB_PATH,
    persist: bool = True,
    config: SchedulerConfig | None = None,
) -> dict[str, Any]:
    result = run_schedule(dataset, config)
    if persist and db_path is not None:
        save_run(db_path, result)
    return result


def run_input(
    input_dir: str | Path = DEFAULT_INPUT_DIR,
    *,
    db_path: str | Path | None = DEFAULT_DB_PATH,
    persist: bool = True,
    hunger_threshold_seconds: float = 300.0,
) -> dict[str, Any]:
    dataset = load_dataset(input_dir)
    config = SchedulerConfig(hunger_threshold_seconds=hunger_threshold_seconds)
    return run_dataset(dataset, db_path=db_path, persist=persist, config=config)


def run_payload(
    payload: dict[str, Any],
    *,
    db_path: str | Path | None = DEFAULT_DB_PATH,
    persist: bool = True,
    hunger_threshold_seconds: float = 300.0,
    source: str = "api",
) -> dict[str, Any]:
    dataset = normalize_dataset(payload, source=source)
    config = SchedulerConfig(hunger_threshold_seconds=hunger_threshold_seconds)
    return run_dataset(dataset, db_path=db_path, persist=persist, config=config)
