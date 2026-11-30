"""Run the local gateway CLI with ``python -m gateway``."""

from .cli import local_main


if __name__ == "__main__":
    raise SystemExit(local_main())
