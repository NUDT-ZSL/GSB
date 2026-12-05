"""Shared unittest fixtures and path bootstrap."""

from __future__ import annotations

import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mooring_kernel.config import load_config  # noqa: E402
from mooring_kernel.generator import generate_dataset  # noqa: E402
from mooring_kernel.pipeline import run_pipeline  # noqa: E402

CONFIG_PATH = ROOT / "config" / "sample_config.json"


@contextmanager
def workspace():
    """Create a deterministic generated workspace and run the full pipeline."""
    with tempfile.TemporaryDirectory(prefix="mooring-kernel-test-") as temporary:
        root = Path(temporary)
        input_dir = root / "generated"
        output_dir = root / "output"
        config = load_config(CONFIG_PATH)
        truth = generate_dataset(config, input_dir)
        result = run_pipeline(config, input_dir, output_dir)
        yield root, config, truth, result
