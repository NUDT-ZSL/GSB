"""Deterministic field-language adaptation and acceptance kernel."""

import os as _os

_os.environ.setdefault("MALLOC_ARENA_MAX", "2")
_os.environ.setdefault("PYTORCH_CPU_ALLOC_CONF", "expandable_segments:True")

__version__ = "1.0.0"
