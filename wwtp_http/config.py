from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "reports" / "validation.json"

SEED = 20261129
DATASET_VERSION = "wwtp-2026-11-v1"
MANIFEST_VERSION = 1

STATIONS = ("WWTP-A1", "WWTP-B2", "WWTP-C3")
PERIOD_START = datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc)
PERIOD_DAYS = 14
SAMPLE_INTERVAL_MINUTES = 30

# A fixed generation timestamp keeps Last-Modified and validation reports stable.
LAST_MODIFIED = "Sun, 15 Nov 2026 00:00:00 GMT"
GENERATED_AT = "2026-11-15T00:00:00Z"

SUPPORTED_MEDIA_TYPES = ("application/json", "text/csv")
SUPPORTED_ENCODINGS = ("identity", "gzip")

CSV_FIELDS = (
    "station_id",
    "timestamp",
    "cod_mg_l",
    "ammonia_n_mg_l",
    "ph",
    "flow_m3_h",
    "note",
)

MANIFEST_FILENAME = "manifest.json"
