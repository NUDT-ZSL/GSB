"""工作区文件读写、哈希与场景装载。"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .codes import BusinessError, INPUT_FILE_MISSING, SCENARIO_NOT_FOUND


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_hash(obj: Any) -> str:
    """对 JSON 安全对象做确定性哈希（键排序、紧凑分隔）。"""
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_json(path: Path, obj: Any, *, indent: int = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(obj, handle, indent=indent, ensure_ascii=False)
        handle.write("\n")


def read_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl(path: Path, rows: Iterable[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
            count += 1
    return count


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    """写 CSV；``fieldnames=None`` 时按嵌套展开后的键并集自动生成列。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    flattened = [_flatten_row(row) for row in rows]
    if fieldnames is None:
        fieldnames = []
        seen = set()
        for flat in flattened:
            for key in flat:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for flat in flattened:
            writer.writerow(flat)


def _flatten_row(row: dict, prefix: str = "") -> dict:
    """把嵌套字典/列表展开为 CSV 可写的标量字符串。"""
    flat: dict[str, Any] = {}
    for key, value in row.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten_row(value, f"{name}."))
        elif isinstance(value, (list, tuple)):
            flat[name] = json.dumps(value, ensure_ascii=False, sort_keys=True)
        elif value is None:
            flat[name] = ""
        else:
            flat[name] = value
    return flat


class ScenarioBundle:
    """一个场景目录下的清单、配置、事件脚本与路径。"""

    def __init__(self, scenario_dir: Path):
        self.dir = Path(scenario_dir)
        self.manifest_path = self.dir / "manifest.json"
        self.config_path = self.dir / "config.json"
        self.script_path = self.dir / "step_script.json"
        for path, label in (
            (self.manifest_path, "manifest.json"),
            (self.config_path, "config.json"),
            (self.script_path, "step_script.json"),
        ):
            if not path.exists():
                raise BusinessError(SCENARIO_NOT_FOUND, f"场景目录缺少 {label}: {path}")
        self.manifest = read_json(self.manifest_path)
        self.config = read_json(self.config_path)
        self.script = read_json(self.script_path)
        self.name = self.manifest.get("scenario", self.dir.name)
        self._shard_cache: dict[str, np.ndarray] = {}
        self._index_by_order = {item["order_index"]: item for item in self.manifest["sample_index"]}
        self._index_by_id = {item["sample_id"]: item for item in self.manifest["sample_index"]}

    @classmethod
    def load(cls, workspace: Path, scenario: str) -> "ScenarioBundle":
        scenario_dir = Path(workspace) / "scenarios" / scenario
        if not scenario_dir.exists():
            raise BusinessError(
                SCENARIO_NOT_FOUND,
                f"工作区中不存在场景 '{scenario}'（期望目录 {scenario_dir}）",
                {"available": list_scenarios(workspace)},
            )
        return cls(scenario_dir)

    def sample_meta(self, order_index: int) -> dict:
        try:
            return self._index_by_order[order_index]
        except KeyError as exc:
            raise BusinessError(
                "CKPT_QUEUE_REF_INVALID",
                f"消费顺序位点 {order_index} 不在清单 sample_index 中",
            ) from exc

    def load_shard(self, shard_id: str) -> np.ndarray:
        if shard_id in self._shard_cache:
            return self._shard_cache[shard_id]
        shard = next((s for s in self.manifest["shards"] if s["shard_id"] == shard_id), None)
        if shard is None:
            raise BusinessError(INPUT_FILE_MISSING, f"清单声明了未知分片 {shard_id}")
        path = self.dir / shard["path"]
        if not path.exists():
            raise BusinessError(INPUT_FILE_MISSING, f"分片数据文件缺失: {path}")
        array = np.load(path, allow_pickle=False)
        self._shard_cache[shard_id] = array
        return array

    def load_sample_array(self, ref: dict) -> np.ndarray:
        """按清单引用从 .npy 分片中真实读取单个样本数组。"""
        shard_array = self.load_shard(ref["shard_id"])
        local_index = int(ref["local_index"])
        return np.array(shard_array[local_index], copy=True)

    def file_hashes(self) -> dict[str, str]:
        return {
            "manifest_sha256": sha256_file(self.manifest_path),
            "config_sha256": sha256_file(self.config_path),
            "script_sha256": sha256_file(self.script_path),
        }


def list_scenarios(workspace: Path) -> list[str]:
    scenarios_root = Path(workspace) / "scenarios"
    if not scenarios_root.exists():
        return []
    return sorted(p.name for p in scenarios_root.iterdir() if p.is_dir() and (p / "manifest.json").exists())


def tree_sha256(root: Path) -> dict[str, str]:
    """对目录下所有常规文件按相对路径计算哈希（确定性排序）。"""
    root = Path(root)
    result: dict[str, str] = {}
    if not root.exists():
        return result
    for path in sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.relative_to(root).as_posix()):
        result[path.relative_to(root).as_posix()] = sha256_file(path)
    return result
