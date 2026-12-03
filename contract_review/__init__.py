"""Contract seal/signature compliance review toolkit.

Pure NumPy + Pillow implementation of seeded synthetic contract pages,
grid HOG/stat embeddings, MIL page classifiers, gradient heatmaps with
dual-threshold segmentation, prior-aware candidate scoring/dedup,
template compliance checks, disambiguation, persistence and incremental
consistency verification.
"""

from .config import Box, Config, TemplateLayout, load_config, save_config
from .errors import ContractReviewError, DecodeError, SchemaError

__all__ = [
    "Box",
    "Config",
    "TemplateLayout",
    "load_config",
    "save_config",
    "ContractReviewError",
    "DecodeError",
    "SchemaError",
]

__version__ = "1.0.0"
