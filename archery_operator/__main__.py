"""Allow `python -m archery_operator ...`."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
