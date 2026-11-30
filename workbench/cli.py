from __future__ import annotations

import argparse
import json
from pathlib import Path

from .core import WorkbenchError, execute


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run one local event-index batch and print JSON artifacts"
    )
    parser.add_argument("config", type=Path, help="path to a workbench JSON config")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="emit compact JSON instead of an indented document",
    )
    args = parser.parse_args(argv)

    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        result = execute(config)
    except (OSError, json.JSONDecodeError) as error:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "E_CONFIG_READ",
                        "config_item": "config",
                        "message": str(error),
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    except WorkbenchError as error:
        print(
            json.dumps(
                {"ok": False, "error": error.to_dict()},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    print(
        json.dumps(
            {"ok": True, "result": result},
            ensure_ascii=False,
            indent=None if args.compact else 2,
            separators=(",", ":") if args.compact else None,
            allow_nan=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
