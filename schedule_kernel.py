#!/usr/bin/env python3
"""Local scheduling kernel CLI.

Examples:
    python3 schedule_kernel.py generate --out-dir samples
    python3 schedule_kernel.py run --scenario samples/hard_block.json \
        --out artifacts/hard_block
    python3 schedule_kernel.py check --scenario samples/hard_block.json \
        --run-dir artifacts/hard_block
"""

from port_scheduler.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
