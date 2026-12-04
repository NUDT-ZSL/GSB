"""Allow ``python3 -m course_sim`` as an alternate CLI entry point."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
