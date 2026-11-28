from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from seismic_exhibit.models import parse_project  # noqa: E402


@pytest.fixture(scope="session")
def sample_payload() -> dict:
    with (ROOT / "samples" / "demo_project.json").open("r", encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture()
def raw_project(sample_payload: dict) -> dict:
    return copy.deepcopy(sample_payload)


@pytest.fixture()
def project(raw_project: dict):
    return parse_project(raw_project)

