from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "data" / "handover_config.json"
DEFAULT_STREAM_PATH = PROJECT_ROOT / "data" / "sample_handover_stream.json"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "handover_diagnosis.db"
DEFAULT_JSON_PATH = PROJECT_ROOT / "output" / "diagnosis_result.json"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "output" / "diagnosis_report.md"
VENDOR_TK_RUNTIME = PROJECT_ROOT / "vendor" / "tk-runtime"
