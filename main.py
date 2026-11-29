#!/usr/bin/env python3
"""Compatibility entry point; delegates to tile_ring.main."""

from tile_ring import main


if __name__ == "__main__":
    raise SystemExit(main())
