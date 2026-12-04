"""pytest 根引导：保证无论以何种方式启动都能导入项目内的 ``rvs`` 包。"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
