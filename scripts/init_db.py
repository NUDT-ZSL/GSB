#!/usr/bin/env python3
"""Create or migrate the local SQLite database without starting HTTP."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway.storage import Database


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/gateway.sqlite3")
    args = parser.parse_args()
    database = Database(Path(args.db))
    database.initialize()
    print(
        json.dumps(
            {
                "status": "initialized",
                "db_path": str(Path(args.db).resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
