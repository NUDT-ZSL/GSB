"""Deterministic course-project battle-unit effect simulator.

Only the Python standard library is used.  The public entry points are:

* :func:`course_sim.generator.generate_project`
* :func:`course_sim.validation.load_project`
* :func:`course_sim.engine.simulate_project`
* :func:`course_sim.engine.query_diagnostic`
* :func:`course_sim.engine.incremental_recheck`
"""

from .engine import (
    incremental_recheck,
    query_diagnostic,
    simulate_project,
    timeline_digest,
)
from .errors import SchemaError
from .generator import generate_project
from .validation import load_project, validate_project

__all__ = [
    "SchemaError",
    "generate_project",
    "incremental_recheck",
    "load_project",
    "query_diagnostic",
    "simulate_project",
    "timeline_digest",
    "validate_project",
]
