#!/usr/bin/env python3
"""派出台统一入口。

用法：
    python3 main.py generate [--seed N] [--out-dir D]
    python3 main.py run [--fresh] [--stop-after-round N] [--workdir D]
    python3 main.py append-check [--workdir D]
    python3 main.py query -i INS-01 -r 2 [--workdir D]
    python3 main.py serve [--port 8765]
    python3 main.py check

也可以直接运行各模块：sample_generator.py / dispatcher.py /
query_interface.py / acceptance_check.py。
"""

from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    command, rest = argv[0], argv[1:]
    if command == "generate":
        from sample_generator import main as gen_main
        return gen_main(rest)
    if command == "run":
        from dispatcher import main as dispatch_main
        return dispatch_main(["run", *rest])
    if command == "append-check":
        from dispatcher import main as dispatch_main
        return dispatch_main(["append-check", *rest])
    if command == "query":
        from query_interface import main as query_main
        return query_main(["query", *rest])
    if command == "serve":
        from query_interface import main as query_main
        return query_main(["serve", *rest])
    if command == "check":
        from acceptance_check import main as check_main
        return check_main(rest)
    print(f"未知子命令：{command}", file=sys.stderr)
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
