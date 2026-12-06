"""Fixed-seed scenario generator entry point.

Usage:
    python generate_messages.py
    python generate_messages.py --seed 20261207 --messages 32 --out data/scenario.json
"""

import sys

from railcodec.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
