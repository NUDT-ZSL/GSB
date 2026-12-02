"""Allow ``python3 -m port_drill``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
