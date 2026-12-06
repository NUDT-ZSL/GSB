"""Allow ``python -m pottery_nmf`` to act as the CLI."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
