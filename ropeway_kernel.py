#!/usr/bin/env python3
"""Entry point for the ropeway orchestration kernel.

Examples
--------
python3 ropeway_kernel.py all
python3 ropeway_kernel.py generate --seed 20261208
python3 ropeway_kernel.py run
python3 ropeway_kernel.py verify
python3 ropeway_kernel.py selftest
python3 ropeway_kernel.py validate-config \
    --config outputs/generated/shard_config_invalid.json
"""

from ropeway.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
