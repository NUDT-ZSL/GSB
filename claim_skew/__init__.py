"""Local claim-document skew detection and two-stage aggregation."""

__version__ = "1.0.0"

from .pipeline import build_report, run_pipeline

__all__ = ["build_report", "run_pipeline"]
