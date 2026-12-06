"""Allow `python -m speech_batch`."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())

