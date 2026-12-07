"""Allow ``python -m voice_face`` to invoke the CLI."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
