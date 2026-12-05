"""支持 ``python3 -m ocean_fl ...`` 调用。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
