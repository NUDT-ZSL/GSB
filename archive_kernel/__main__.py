"""Allow ``python -m archive_kernel`` to use the CLI."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
