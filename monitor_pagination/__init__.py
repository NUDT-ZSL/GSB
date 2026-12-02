"""Offline, snapshot-based pagination for monitoring-event version chains."""

from .engine import PaginationEngine, verify_expected_pages
from .generator import generate_sample
from .storage import build_database

__all__ = [
    "PaginationEngine",
    "build_database",
    "generate_sample",
    "verify_expected_pages",
]
