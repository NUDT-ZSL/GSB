"""Deterministic offline tomato timelapse edit kernel.

The public entry point is ``python -m tomato_edit``.  Ground-truth files are
intentionally isolated from the edit and drift-detection pipeline; only the
verification helper reads them.
"""

from . import config

__all__ = ["config"]
__version__ = config.VERSION
