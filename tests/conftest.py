from __future__ import annotations

from pathlib import Path

import pytest

from skillrag.generator import generate
from skillrag.pipeline import build_artifacts


@pytest.fixture(scope="session")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("corpus")
    data = root / "data"
    run = root / "run"
    manifest = generate(seed=7, out_dir=data)
    build_manifest = build_artifacts(data, run, seed=7)
    return {"root": root, "data": data, "run": run, "manifest": manifest, "build": build_manifest}
