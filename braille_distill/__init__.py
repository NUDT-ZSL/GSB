"""Offline LoRA-ensemble distillation and block-wise int8 quantization toolkit.

The package implements a fully deterministic, NumPy-only workflow for three
Chinese braille rule domains: current braille (``current``), double-spelling
contraction braille (``pinyin``) and math/physics/chemistry notation
(``science``).  No network access or pretrained weights are required.
"""

__all__ = [
    "vocab",
    "data",
    "model",
    "adapters",
    "teachers",
    "student",
    "quantize",
    "evaluate",
    "benchmark",
    "pipeline",
    "cli",
    "errors",
]

__version__ = "1.0.0"
