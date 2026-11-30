from __future__ import annotations

import argparse
from pathlib import Path

from duty_scheduler.db import initialize_database


def main() -> None:
    parser = argparse.ArgumentParser(
        description="初始化值班排班 SQLite 数据库"
    )
    parser.add_argument(
        "--db",
        required=True,
        help="要初始化或重置的 SQLite 数据库路径",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="若数据库已存在则先删除后重建",
    )
    args = parser.parse_args()
    db_path = Path(args.db)
    initialize_database(db_path, reset=args.reset)
    print(f"数据库已初始化: {db_path}")


if __name__ == "__main__":
    main()
