"""Deterministic multilingual broadcast subtitle layout and rendering.

The package intentionally keeps the Unicode, shaping, layout, rendering and
incremental-scheduling stages separate.  This makes the intermediate records
auditable and allows the acceptance tests to compare every stage independently.
"""

from .bidi import BidiResult, BidiChar, resolve_bidi
from .layout import layout_subtitle
from .model import Project, Style, Subtitle, load_project, save_project
from .shaping import ShapeResult, ShapedGlyph, shape_text

__all__ = [
    "BidiChar",
    "BidiResult",
    "Project",
    "ShapeResult",
    "ShapedGlyph",
    "Style",
    "Subtitle",
    "layout_subtitle",
    "load_project",
    "resolve_bidi",
    "save_project",
    "shape_text",
]

__version__ = "1.0.0"
