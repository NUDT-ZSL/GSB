import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from studio_render import generate_project, Project, RenderEngine


@pytest.fixture(scope="session")
def project() -> Project:
    return Project.from_dict(generate_project())


@pytest.fixture()
def engine() -> RenderEngine:
    return RenderEngine(workers=2)
