"""Local workbench for merging buoy-observation LoRA adapters.

The package is intentionally CPU-only and NumPy-first for the merge /
acceptance path so that the resource envelope is easy to reason about.
PyTorch is only used by ``scripts/build_local_env.py`` to create the
reference base model and the three pre-trained adapters.
"""

from .errors import BusinessError

__all__ = ["BusinessError"]

