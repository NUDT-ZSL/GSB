import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import torch

from elevator_audit.config import AuditConfig
from elevator_audit.model import build_model
from elevator_audit.reference import load_reference


@pytest.fixture(scope="session")
def cfg():
    config = AuditConfig(torch_threads=2)
    torch.set_num_threads(2)
    return config


@pytest.fixture(scope="session")
def reference(cfg, tmp_path_factory):
    out_dir = str(tmp_path_factory.mktemp("reference"))
    return load_reference(cfg, scale=1, out_dir=out_dir)


@pytest.fixture(scope="session")
def scaled_reference(cfg, tmp_path_factory):
    out_dir = str(tmp_path_factory.mktemp("reference_x3"))
    return load_reference(cfg, scale=3, out_dir=out_dir)


@pytest.fixture()
def model(cfg):
    return build_model(cfg)
