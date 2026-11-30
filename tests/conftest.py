import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


os.environ.setdefault("EXPERIMENT_STATE_PATH", ":memory:")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import app  # noqa: E402


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)
