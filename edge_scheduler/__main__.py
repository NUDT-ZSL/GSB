"""Allow `python -m edge_scheduler` to use the same CLI as main.py."""

from main import main

raise SystemExit(main())
