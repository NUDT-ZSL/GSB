"""重分区结果持久化与查询（业务要求 7）。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    os.replace(temporary, path)


def write_json(path: str | Path, payload: object) -> None:
    """以排序键、固定缩进写入 JSON，保证重复执行字节级一致。"""

    content = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    _atomic_write_text(Path(path), content + "\n")


def read_json(path: str | Path) -> object:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_text(path: str | Path, content: str) -> None:
    _atomic_write_text(Path(path), content)


def file_fingerprint(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ResultStore:
    """本地结果仓库，封装写入、读取与查询。"""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def path(self, name: str) -> Path:
        return self.directory / name

    def write(self, name: str, payload: object) -> Path:
        target = self.path(name)
        if isinstance(payload, str):
            write_text(target, payload)
        else:
            write_json(target, payload)
        return target

    def read(self, name: str) -> object:
        return read_json(self.path(name))

    def exists(self, name: str) -> bool:
        return self.path(name).exists()

    def query_replica(self, replica_id: str) -> object | None:
        assignments = self.read("replica_assignments.json")
        return assignments.get(replica_id)

    def query_node(self, node: str) -> list[object]:
        node_inventory = self.read("node_inventory.json")
        return node_inventory.get(node, [])

    def fingerprints(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for path in sorted(self.directory.glob("*")):
            if path.is_file() and not path.name.endswith(".tmp"):
                result[path.name] = file_fingerprint(path)
        return result
