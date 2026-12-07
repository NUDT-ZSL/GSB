"""Allow ``python -m isolation_replay`` execution."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
