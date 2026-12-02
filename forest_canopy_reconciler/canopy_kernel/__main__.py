"""支持 ``python -m canopy_kernel`` 调用 CLI。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
