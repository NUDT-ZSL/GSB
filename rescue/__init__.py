"""Mountain-rescue UDP receiver recovery kernel (stdlib only).

Modules:
    config     - configuration loading and path resolution
    generator  - fixed-seed traffic / network-truth generator
    storage    - SQLite persistence for window state and retransmit requests
    kernel     - main event-driven reassembly kernel
    reference  - independent reference reassembler (oracle)
    compare    - report comparison / diff classification
    verification - SQLite restart continuation acceptance check
    cli        - command line entry point (`python -m rescue ...`)
"""

__version__ = "1.0.0"
REPORT_VERSION = "rescue-report/v1"
TRACE_VERSION = "rescue-trace/v1"
CONFIG_VERSION = "rescue-config/v1"
