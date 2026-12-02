from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gate_wheel.generator import canonical_json_bytes, generate_files


@pytest.fixture()
def sample_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    generate_files(workspace, 20261203)
    return workspace


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.write_bytes(canonical_json_bytes(value))


def run_cli(*args: str, cwd: Path | None = None):
    import subprocess
    import sys

    return subprocess.run(
        [sys.executable, "-m", "gate_wheel", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )

