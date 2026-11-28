"""Deterministic ceramic restoration pipeline.

The package deliberately uses only NumPy, Flask and the Python standard
library.  All persisted geometry is stored in explicit little-endian binary
files so that it can be archived independently of Python.
"""

from .config import DEFAULT_CONFIG
from .mesh import Mesh

__all__ = ["DEFAULT_CONFIG", "Mesh"]

__version__ = "1.0.0"
