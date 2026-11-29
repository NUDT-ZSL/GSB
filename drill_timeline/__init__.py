"""Evacuation drill multi-camera timeline tools."""

__version__ = "0.1.0"

__all__ = ["analyze_project", "generate_project", "__version__"]


def __getattr__(name: str):
    if name == "analyze_project":
        from .analyzer import analyze_project

        return analyze_project
    if name == "generate_project":
        from .generator import generate_project

        return generate_project
    raise AttributeError(name)
