#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from railway_sre.config import load_config, validate_for_startup  # noqa: E402


def _remove_database_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建生产/影子 SQLite 数据库并校验规则")
    parser.add_argument("--root", default=None)
    parser.add_argument("--reset", action="store_true", help="清空数据库、账本与已生成样本")
    args = parser.parse_args(argv)

    config = load_config(args.root)
    schema_path = config.root / "db" / "schema.sql"
    schema = schema_path.read_text(encoding="utf-8")
    if args.reset:
        pidfile = config.root / "data" / "services.json"
        if pidfile.exists():
            try:
                pids = json.loads(pidfile.read_text(encoding="utf-8")).get("processes", {})
            except (json.JSONDecodeError, OSError):
                pids = {}
            alive = [
                (name, int(pid))
                for name, pid in pids.items()
                if os.path.exists(f"/proc/{pid}")
            ]
            if alive:
                print(
                    "服务仍在运行，拒绝重置数据库；请先执行 "
                    "python3 scripts/start_services.py stop。运行中服务: "
                    + ", ".join(f"{name}({pid})" for name, pid in alive),
                    file=sys.stderr,
                )
                return 3
        for database_name in config.app["databases"]:
            _remove_database_files(config.database_path(database_name))
        for path in (
            config.ledger_path,
            config.ledger_path.with_name(f".{config.ledger_path.name}.lock"),
            config.root / "data" / "samples.json",
            config.root / "data" / "services.json",
        ):
            if path.exists():
                path.unlink()
        if config.reports_dir.exists():
            for path in config.reports_dir.glob("metrics_*.json"):
                path.unlink()
            for path in config.reports_dir.glob("audit_*.json"):
                path.unlink()

    for database_name in config.app["databases"]:
        path = config.database_path(database_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
        try:
            connection.executescript(schema)
            connection.commit()
        finally:
            connection.close()
    config.reports_dir.mkdir(parents=True, exist_ok=True)
    config.ledger_path.parent.mkdir(parents=True, exist_ok=True)

    validate_for_startup(config)
    print(
        json.dumps(
            {
                "ok": True,
                "reset": args.reset,
                "databases": {
                    name: str(config.database_path(name))
                    for name in config.app["databases"]
                },
                "tables": config.app["known_tables"],
                "ledger": str(config.ledger_path),
                "routing_rules": "config/routing_rules.json",
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
