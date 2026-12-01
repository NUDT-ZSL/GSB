"""Stroke Workbench — offline, scope-limited glyph stroke editing.

The package implements a deterministic pipeline for editing a single annotated
stroke inside a glyph draft while proving that every point outside the circled
stroke interval is preserved exactly.
"""

__version__ = "1.0.0"

BUSINESS_CODES = {
    "E_EDIT": "natural-language instruction could not be resolved into a valid edit",
    "E_SPACING": "redrawn stroke violates the kerning-table safe spacing",
    "E_SNAPSHOT": "snapshot contour does not match the parameter snapshot",
}
