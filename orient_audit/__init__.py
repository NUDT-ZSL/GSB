"""Orienteering result audit kernel (Python standard library only).

Public entry points:
    orient_audit.cli.main        - command line entry
    orient_audit.samplegen       - fixed-seed local sample generation
    orient_audit.schema          - terrain / rules / tracks loading & validation
    orient_audit.spatial         - grid queries and segment/grid traversal
    orient_audit.events          - checkpoint arrival/departure evaluation
    orient_audit.audit           - full player/bundle adjudication
    orient_audit.incremental     - local edit + incremental recompute + diff
    orient_audit.acceptance      - constructed-sample acceptance checks
"""

__version__ = "1.0.0"
KERNEL_NAME = "orient-audit-kernel"
RESULT_FORMAT = "orient-audit-result/1.0"

SEED = 20261206
