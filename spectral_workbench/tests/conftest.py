"""pytest 会话级夹具：测试前确保 canonical outputs/ 已由固定种子流水线产出。"""

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope="session", autouse=True)
def ensure_pipeline_outputs():
    from spectra_lab.config import ATTRIBUTION_LIST_JSON
    from spectra_lab.pipeline import run_pipeline

    if not ATTRIBUTION_LIST_JSON.exists():
        run_pipeline()
    yield
