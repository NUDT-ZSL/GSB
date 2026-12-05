#!/usr/bin/env python3
"""Local entry point for the virtual-studio seam correction chain.

Run ``python run_pipeline.py`` to prepare the deterministic fixture (if needed
by the generator), execute the full chain, repeatability checks, local
recompute comparison and SQLite persistence.
"""

from studio_seam.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
