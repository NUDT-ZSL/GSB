#!/usr/bin/env python3
"""Convenience root entry point for the interactive workbench.

Equivalent to ``python -m dentalpool.demo``.  All real logic lives in the
``dentalpool`` package.
"""

import sys

from dentalpool.demo import main


if __name__ == "__main__":
    sys.exit(main())
