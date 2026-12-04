"""项目路径与运行参数解析。"""

from __future__ import annotations

import os
from pathlib import Path

from . import DEFAULT_HOST, DEFAULT_PORT

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"


def resolve_data_dir(data_dir: str | os.PathLike[str] | None = None) -> Path:
    """返回数据目录：显式参数 > ``RVS_DATA_DIR`` 环境变量 > 项目内 ``data``。"""
    if data_dir is not None:
        return Path(data_dir).expanduser().resolve()
    env_dir = os.environ.get("RVS_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return DEFAULT_DATA_DIR


def resolve_host(host: str | None = None) -> str:
    return host or os.environ.get("RVS_HOST") or DEFAULT_HOST


def resolve_port(port: int | str | None = None) -> int:
    if port is not None:
        return int(port)
    return int(os.environ.get("RVS_PORT", DEFAULT_PORT))
