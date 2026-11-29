"""Allow ``python -m hotel_autoscaler`` to run the CLI."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
