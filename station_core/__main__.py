"""支持 ``python3 -m station_core verify|run|restore``。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
