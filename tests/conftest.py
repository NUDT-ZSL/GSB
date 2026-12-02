from __future__ import annotations

from pathlib import Path

import pytest

from spectral_orchestrator.generator import GeneratorConfig, generate_inputs


@pytest.fixture()
def generated_inputs(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    generate_inputs(
        data_dir,
        GeneratorConfig(
            seed=20261203,
            member_count=40,
            device_count=6,
            failure_count=6,
            join_count=4,
        ),
    )
    return data_dir

