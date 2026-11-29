from __future__ import annotations

import json
from pathlib import Path

from rpd_kernel.model import Project

ROOT = Path(__file__).resolve().parents[1]
PROJECT_PATH = ROOT / "data" / "project.json"
ANNOTATION_PATH = ROOT / "data" / "annotations.json"


def load_project_data():
    return json.loads(PROJECT_PATH.read_text(encoding="utf-8"))


def load_annotations():
    return json.loads(ANNOTATION_PATH.read_text(encoding="utf-8"))


def load_project():
    return Project.from_dict(load_project_data())
