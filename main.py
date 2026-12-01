"""Convenience entry point: `python main.py --config config.json`."""

from dpo_training.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
