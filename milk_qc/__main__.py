"""Allow ``python -m milk_qc`` to use the CLI."""

from .cli import main

raise SystemExit(main())
