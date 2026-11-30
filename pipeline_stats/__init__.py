"""Local SQLite statistics collection and query-plan refresh kernel."""

from .stats import build_equi_depth_histogram, estimate_ndv, stale_degree

__all__ = [
    "build_equi_depth_histogram",
    "estimate_ndv",
    "stale_degree",
]

