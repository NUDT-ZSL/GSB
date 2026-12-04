"""Root-level entry point: ``python main.py --seed ... --collapse-threshold ...``."""

from puppet_skinning.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

