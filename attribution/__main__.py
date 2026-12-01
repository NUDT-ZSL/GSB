"""允许以 ``python3 -m attribution [run|selftest|request|model|checksum]`` 调用入口。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
