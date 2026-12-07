from __future__ import annotations

import os
from pathlib import Path


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = WORKSPACE_ROOT / "data" / "archive_review.db"
DB_PATH = Path(os.environ.get("ARCHIVE_DB_PATH", str(DEFAULT_DB_PATH)))
SAMPLE_ROOT = Path(os.environ.get("ARCHIVE_SAMPLE_ROOT", str(WORKSPACE_ROOT / "sample_data")))
