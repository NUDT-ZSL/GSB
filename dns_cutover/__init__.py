"""DNS 切换裁决内核（本地确定性仿真，不接触真实 DNS 或后端）。"""

from .engine import run_project
from .generator import generate_project

__all__ = ["run_project", "generate_project"]
__version__ = "1.0.0"
