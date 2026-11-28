"""兼容直接执行 main.py 的入口。"""

from weather_repair.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
