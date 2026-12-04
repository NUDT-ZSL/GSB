"""Offline workstation operation analysis kernel.

The package is deliberately dependency-light: NumPy and Pillow are used for
frame analysis, while SQLite access uses the Python standard library.
"""

from .pipeline import analyze_sample

__all__ = ["analyze_sample"]
__version__ = "1.0.0"
