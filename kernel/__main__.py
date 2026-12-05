"""Allow ``python3 -m kernel run|query|verify``."""

from __future__ import annotations

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
