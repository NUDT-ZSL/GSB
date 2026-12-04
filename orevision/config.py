"""配置加载：JSON 配置 + 点路径访问，所有模块共享同一配置。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "default.json"


class Config:
    """轻量配置对象，支持 ``cfg.get("flat", "cap_factor")`` 形式。"""

    def __init__(self, data: Dict[str, Any], base_dir: Path | None = None):
        self._data = data
        self.base_dir = Path(base_dir) if base_dir else DEFAULT_CONFIG_PATH.parent.parent

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
        with open(cfg_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return cls(data, base_dir=cfg_path.parent.parent)

    def get(self, section: str, key: str | None = None, default: Any = None) -> Any:
        node: Any = self._data.get(section, {})
        if key is None:
            return node
        if isinstance(node, dict) and key in node:
            return node[key]
        return default

    def section(self, name: str) -> Dict[str, Any]:
        return self._data.get(name, {})

    def top(self, key: str, default: Any = None) -> Any:
        """读取配置顶层键（如 seed、diameter_bins_px）。"""
        return self._data.get(key, default)

    @property
    def raw(self) -> Dict[str, Any]:
        return copy.deepcopy(self._data)

    def resolve_path(self, key: str) -> Path:
        """解析 ``paths`` 段中的相对路径（相对于项目根）。"""
        rel = self.get("paths", key)
        path = Path(rel)
        return path if path.is_absolute() else (self.base_dir / path)

    def with_overrides(self, overrides: Dict[str, Any]) -> "Config":
        """返回合并了点分覆盖项的新配置（测试用）。"""
        data = copy.deepcopy(self._data)
        for dotted, value in overrides.items():
            parts = dotted.split(".")
            node = data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        return Config(data, base_dir=self.base_dir)

    def dump(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
