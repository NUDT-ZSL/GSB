"""Allow ``python -m component_retrieval``."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
