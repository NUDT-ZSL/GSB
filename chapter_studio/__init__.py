"""Deterministic chapter UI compositing and verification toolkit."""

from .compositor import CompositeResult, composite_premultiplied
from .generator import generate_chapter
from .model import ChapterProject, Layer, TextRegion

__all__ = [
    "ChapterProject",
    "CompositeResult",
    "Layer",
    "TextRegion",
    "composite_premultiplied",
    "generate_chapter",
]

