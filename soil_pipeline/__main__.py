"""支持 ``python3 -m soil_pipeline ...`` 调用同一 CLI。"""

from .cli import main

raise SystemExit(main())
