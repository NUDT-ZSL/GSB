#!/usr/bin/env python3
"""Entry point for the gate savepoint adjudication kernel.

Examples:
    python3 run.py run --case samples/gate_shift_case.json --outdir output/demo
    python3 run.py parse --script samples/gate_release_script.json
    python3 run.py drift --base samples/gate_release_script.json \
        --modified samples/modified/gate_release_script_shifted.json
    python3 -m unittest discover -s tests -v
"""

from gatekernel.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
