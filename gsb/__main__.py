"""Allow ``python -m gsb --roll-dir ...`` as a shortcut for analysis."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
