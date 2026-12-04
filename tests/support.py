from __future__ import annotations

import shutil
from pathlib import Path

from solar_aggregator.generation import generate_all


ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = ROOT / "data" / "scenarios"
TEST_RUN_ROOT = ROOT / "artifacts" / "tests"


def ensure_scenarios() -> None:
    generate_all(SCENARIO_ROOT, force=True)


def fresh_test_dir(name: str) -> Path:
    path = TEST_RUN_ROOT / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def walk_bytes(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }

