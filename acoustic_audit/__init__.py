"""Offline room-acoustic compute-graph transform and gradient audit toolkit.

Modules
-------
config       : deterministic paths, seed and tolerance policy.
graphio      : deterministic JSON persistence and numpy conversion.
validate     : graph description parsing and business error codes.
generator    : fixed-seed room acoustic graph and manual edge samples.
ops          : operator registry with forward and reverse (VJP) rules.
forward      : topological forward evaluation with cached records.
autodiff     : reverse-mode gradient ledger with provenance.
fd_reference : independent central-difference reference gradients.
fusion       : conservative element-wise fusion plus aggressive merge model.
compare      : analytic vs central-difference comparison by node and band.
equivalence  : fused vs original structural/differential equivalence.
attribution  : three-class deviation attribution.
incremental  : affected-node-only recomputation after parameter changes.
pipeline     : end-to-end orchestration and report persistence.
"""

__version__ = "1.0.0"
