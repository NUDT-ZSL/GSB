"""GemTrace: deterministic multi-facet gemstone path-tracing evaluation kernel.

Modules
-------
rng        : seed-only deterministic SplitMix64 random source (no global RNG).
geom       : mesh parsing, E_GEOM validation, vectorized ray/triangle intersection.
optics     : bilateral Snell refraction, critical angle, Fresnel, Beer absorption.
generate   : fixed-seed sample generator (mesh, setting, materials, scene, truth).
truth      : independent analytical/reference oracle shipped with each sample.
trace      : path-tracing kernel, seeded MC beam sampling, per-facet irradiance.
gap        : gap occlusion visibility, width sweep and hand-derived fixtures.
incremental: single-facet local recompute versus full recompute.
reports    : deterministic JSON/CSV/text writers and SHA-256 manifests.
views      : deterministic SVG overlay and matplotlib PNG diagnostics.
verify     : independent acceptance checks against truth and hand derivation.
cli        : ``python -m gemtrace.cli`` entry point.
"""

__version__ = "1.0.0"
GEOM_BUSINESS_CODE = "E_GEOM"
