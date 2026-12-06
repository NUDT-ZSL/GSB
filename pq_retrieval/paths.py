"""Filesystem locations shared by the CLI and library."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "outputs"
DEFAULT_DATA_ROOT = REPO_ROOT / "data" / "generated"
