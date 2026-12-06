"""Allow ``python3 -m dist_growth`` as an alternate CLI entry."""

from .cli import main

raise SystemExit(main())

