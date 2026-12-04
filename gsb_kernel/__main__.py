"""Allow ``python3 -m gsb_kernel ...`` invocation."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
