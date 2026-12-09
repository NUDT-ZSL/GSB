"""Repeatability diagnostics for gage repeatability studies.

The public entry point is :func:`gage_diag.kernel.diagnose_batch`.
"""

from .kernel import diagnose_batch

__all__ = ["diagnose_batch"]
