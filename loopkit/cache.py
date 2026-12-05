"""内容寻址的处理单元缓存，支撑“只重算受影响单元”的增量流程。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import numpy as np

from .config_util import ensure_dir


class UnitCache:
    """以 ``key`` 命名产物文件；``unit_id`` 记录当前 key 与命中统计。"""

    def __init__(self, cache_dir: str | Path, enabled: bool = True, force: bool = False):
        self.dir = ensure_dir(cache_dir)
        self.art_dir = ensure_dir(self.dir / "artifacts")
        self.index_path = self.dir / "index.json"
        self.enabled = enabled
        self.force = force
        self.index: dict = {}
        if self.index_path.exists():
            try:
                self.index = json.loads(self.index_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.index = {}
        self.hits = 0
        self.misses = 0
        self.recomputed: list[str] = []
        self.reused: list[str] = []

    def _save_index(self) -> None:
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_array(self, unit_id: str, key: str, compute: Callable[[], np.ndarray]) -> np.ndarray:
        path = self.art_dir / f"{key}.npy"
        if self.enabled and not self.force and path.exists():
            arr = np.load(path)
            self.hits += 1
            self.reused.append(unit_id)
            self.index[unit_id] = {"key": key, "kind": "array", "file": path.name}
            return arr
        arr = np.asarray(compute(), dtype=np.float64)
        if self.enabled:
            np.save(path, arr)
            self.index[unit_id] = {"key": key, "kind": "array", "file": path.name}
            self._save_index()
        self.misses += 1
        self.recomputed.append(unit_id)
        return arr

    def get_json(self, unit_id: str, key: str, compute: Callable[[], dict]) -> dict:
        path = self.art_dir / f"{key}.json"
        if self.enabled and not self.force and path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            self.hits += 1
            self.reused.append(unit_id)
            self.index[unit_id] = {"key": key, "kind": "json", "file": path.name}
            return data
        data = compute()
        if self.enabled:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            self.index[unit_id] = {"key": key, "kind": "json", "file": path.name}
            self._save_index()
        self.misses += 1
        self.recomputed.append(unit_id)
        return data

    def stats(self) -> dict:
        return {
            "cache_enabled": self.enabled,
            "hits": self.hits,
            "misses": self.misses,
            "reused_units": self.reused,
            "recomputed_units": self.recomputed,
        }
