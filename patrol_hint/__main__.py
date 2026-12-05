"""Allow ``python3 -m patrol_hint`` to run the analysis CLI."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
