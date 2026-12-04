"""Paths and declarative model/memory coefficients."""

from __future__ import annotations

from pathlib import Path

from . import DEFAULT_SEED

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = PACKAGE_ROOT / "data"
DEFAULT_DATA_DIR = DATA_ROOT / "samples" / f"seed_{DEFAULT_SEED}"
SCENARIO_ROOT = DATA_ROOT / "scenarios"
DEFAULT_DB_PATH = PACKAGE_ROOT / "outputs" / "gpu_scheduler.db"
DEFAULT_RESULT_PATH = PACKAGE_ROOT / "outputs" / "result.json"
ACCEPTANCE_DIR = PACKAGE_ROOT / "artifacts" / "acceptance"

# Memory requirement is an integer declared coefficient times precomputed
# workload.  The coefficient is materialized with every generated dataset so
# a run never depends on hidden global configuration.
MODEL_CATALOG: dict[str, dict[str, object]] = {
    "vision_material": {
        "label": "建材影像识别",
        "model_version": "MV-3.2",
        "memory_coefficient": 2,
        "preemptible": True,
    },
    "text_document": {
        "label": "检测文本复核",
        "model_version": "TD-2.1",
        "memory_coefficient": 1,
        "preemptible": True,
    },
    "multimodal_inspect": {
        "label": "影像文本联合判定",
        "model_version": "MM-1.7",
        "memory_coefficient": 3,
        "preemptible": True,
    },
    "thermal_imaging": {
        "label": "热成像异常检测",
        "model_version": "TH-1.0",
        "memory_coefficient": 2,
        "preemptible": True,
    },
    "edge_inspect": {
        "label": "边缘端影像快检",
        "model_version": "EV-1.0",
        "memory_coefficient": 1,
        "preemptible": True,
    },
}


def catalog_for_seed() -> dict[str, dict[str, object]]:
    return {key: dict(value) for key, value in MODEL_CATALOG.items()}
