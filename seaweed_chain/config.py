"""Workspace paths and default run parameters."""

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = PACKAGE_DIR.parent
DATA_DIR = WORKSPACE_ROOT / "data"
STATE_DIR = WORKSPACE_ROOT / "state"

MAIN_DB = STATE_DIR / "chain.db"
OLD_SAMPLE_DB = STATE_DIR / "old_snapshot_sample.db"
RESUME_ONESHOT_DB = STATE_DIR / "resume_oneshot.db"
RESUME_RESUME_DB = STATE_DIR / "resume_resume.db"
VERSION_WATCH_DB = STATE_DIR / "version_watch.db"

DEFAULT_SEED = 20261203
DEFAULT_MINUTES = 1800
DEFAULT_GAP_RANGE = (8, 14)

CHANNEL_KEYS = ["DO", "PH", "TEMP", "SAL", "FLOW"]
CHANNEL_NAMES = {
    "DO": "溶氧",
    "PH": "pH",
    "TEMP": "水温",
    "SAL": "盐度",
    "FLOW": "流速",
}
