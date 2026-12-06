"""Deterministic transparent multi-coating inspection kernel."""

from .errors import SceneValidationError
from .compositing import CompositeResult, composite_scene
from .io import load_scene
from .models import Camera, InterfaceMesh, Layer, Pit, Scene
from .peeling import Fragment, FragmentTable, PeelResult, peel_scene
from .pits import PitVisibility, evaluate_pit_visibility
from .pipeline import run_pipeline

__all__ = [
    "Camera",
    "CompositeResult",
    "Fragment",
    "FragmentTable",
    "InterfaceMesh",
    "Layer",
    "PeelResult",
    "Pit",
    "PitVisibility",
    "Scene",
    "SceneValidationError",
    "composite_scene",
    "evaluate_pit_visibility",
    "load_scene",
    "peel_scene",
    "run_pipeline",
]
