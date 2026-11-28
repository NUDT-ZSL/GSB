"""便捷运行入口，等价于 python3 -m weather_repair run。"""

from weather_repair.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
