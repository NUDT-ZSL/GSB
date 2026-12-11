"""Default on-disk layout for the local workbench."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
BASE_DIR = ARTIFACTS / "base"
ADAPTER_DIR = ARTIFACTS / "adapters"
DATA_DIR = ARTIFACTS / "data"
MERGED_DIR = ARTIFACTS / "merged"
REPORT_DIR = ARTIFACTS / "reports"
PLATFORM_DIR = ARTIFACTS / "platform"
TRAINING_DIR = ARTIFACTS / "training"

BASE_CONFIG = BASE_DIR / "config.json"
BASE_WEIGHTS = BASE_DIR / "model.safetensors"
VOCAB = DATA_DIR / "vocab.txt"
SAMPLES_DB = DATA_DIR / "buoy_samples.db"
PLATFORM_MERGE_LOG = PLATFORM_DIR / "merge_log.json"
MERGED_WEIGHTS = MERGED_DIR / "merged_model.safetensors"
MERGE_STATS = MERGED_DIR / "merge_stats.json"
ACCEPTANCE_JSON = REPORT_DIR / "acceptance_report.json"
ACCEPTANCE_MD = REPORT_DIR / "acceptance_report.md"

