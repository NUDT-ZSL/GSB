import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from craft_adjudication.pipeline import Pipeline
from craft_adjudication.generator import DEFAULT_SEED


@pytest.fixture()
def pipeline(tmp_path):
    pipe = Pipeline(tmp_path)
    pipe.load(DEFAULT_SEED)
    pipe.adjudicate_all(0)
    pipe.pair()
    pipe.build_verdict_report()
    return pipe
