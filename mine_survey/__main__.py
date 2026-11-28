"""Allow ``python -m mine_survey``."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
