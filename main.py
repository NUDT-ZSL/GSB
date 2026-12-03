#!/usr/bin/env python3
"""Root entry point forwarding to the ``contract_review`` CLI.

Examples:
    python main.py acceptance --work output/contract_review
    python main.py generate --out data/contract_review
    python main.py --help
"""

import sys

from contract_review.cli import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
