"""GSB deterministic rules-project review toolkit."""

from .errors import GsbError, ProjectError, ModificationError
from .generator import generate_project, project_summary, canonical_json
from .engine import ReviewEngine, review_project
from .incremental import incremental_review

__all__ = [
    "GsbError",
    "ProjectError",
    "ModificationError",
    "generate_project",
    "project_summary",
    "canonical_json",
    "ReviewEngine",
    "review_project",
    "incremental_review",
]

__version__ = "1.0.0"
