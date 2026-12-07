"""Offline archaeological trench-recording processing toolkit.

The package is fully local: it uses NumPy for signal processing and the
Python standard library (sqlite3, wave, json, difflib, ...) for persistence,
I/O and independent verification.
"""

PIPELINE_NAME = "excav-record"
PIPELINE_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"

__all__ = ["PIPELINE_NAME", "PIPELINE_VERSION", "SCHEMA_VERSION"]
