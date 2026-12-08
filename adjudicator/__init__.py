"""Speech-clip mixed-precision training adjudication component.

The package implements a self-contained, deterministic adjudication pipeline for
the oral-practice platform batch described in the task README:

* deterministic generation of the fixed-seed speech-clip set, arrival snapshot
  and single-process full-precision step-by-step truth;
* a micro-batch + gradient-accumulation sequence scoring engine with an
  explicit float16 loss-scale / overflow-accounting layer;
* per-window reviewable ledgers (skip reason, scale factor, step counts,
  update count);
* independent verification of score invariance, gradient fidelity, ledger
  consistency, coverage/tail counts, resource limits, input-scheme ownership,
  cross-run determinism and distinguishable business error codes.

The audited gradient chain keeps fp32 master parameters and fp32 per-clip
accumulation (matching the full-precision manual item-by-item reference within
``GRAD_REL_TOL``); float16 is used by the loss-scaling overflow gate with the
same scale/backoff/grow semantics as AMP GradScaler.
"""

__version__ = "1.0.0"
COMPONENT_NAME = "speech-clip-adjudicator"
RULES_VERSION = "speech-adj-rules-1.0"
