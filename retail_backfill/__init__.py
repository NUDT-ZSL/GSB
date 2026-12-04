"""Retail store terminal backfill kernel.

The package is intentionally standard-library only.  Run the CLI with
``python -m retail_backfill.cli --help`` from the project root.
"""

__version__ = "1.0.0"

SCHEMA_VERSION = 1
CHECKPOINT_VERSION = "rb-checkpoint/1"
MANIFEST_SCHEMA = "retail-backfill-manifest/v1"
TERMINALS_SCHEMA = "retail-backfill-terminals/v1"
POLICY_SCHEMA = "retail-backfill-policy/v1"
EVENTS_SCHEMA = "retail-backfill-events/v1"
FAULTS_SCHEMA = "retail-backfill-faults/v1"

LAG_LEVELS = ("L4_CRITICAL", "L3_HIGH", "L2_MEDIUM", "L1_LOW", "L0_CLEAR")


class GracefulInterrupt(BaseException):
    """Raised at a safe batch boundary after a handleable signal."""

    def __init__(self, signal_number: int):
        super().__init__(f"interrupted by signal {signal_number}")
        self.signal_number = signal_number
        self.exit_code = 130 if signal_number in (2, 15) else 128 + signal_number

