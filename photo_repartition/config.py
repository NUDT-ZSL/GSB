"""集中管理默认参数与路径，便于复现实验配置。"""

from __future__ import annotations

from pathlib import Path

DEFAULT_SEED = 20261208
DEFAULT_NODE_COUNT = 6
DEFAULT_SAMPLE_RATE = 0.10
DEFAULT_MIN_SAMPLE = 30
DEFAULT_SKEW_THRESHOLD = 1.5
MAX_SUBPARTITIONS = 8

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = REPO_ROOT / "data"
DEFAULT_STORE_DIR = REPO_ROOT / "store"

METADATA_FILE = "metadata.tsv"
INITIAL_NODES_FILE = "initial_nodes.csv"
DATASET_MANIFEST_FILE = "dataset_manifest.json"

FIELD_SEPARATOR = "|"
EXPECTED_FIELDS = 4
