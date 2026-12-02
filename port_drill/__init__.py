"""Port drill orchestration kernel (stdlib only).

Modules
-------
config      load and resolve ``plan.json``
generate    deterministic seeded sample generator for the three input files
intervals   merged outage interval helpers
validate    registry / window / event referential validation
engine      main event-driven dependency propagation engine
reference   independent moment-by-moment full-recompute reference propagator
drill       window constraint solving and conflict classification
scoring     reproducible plan scoring and action prioritisation
pipeline    end-to-end orchestration and artifact writing
cli         ``python3 -m port_drill`` entry point
"""

__version__ = "1.0.0"
__all__ = ["__version__"]
