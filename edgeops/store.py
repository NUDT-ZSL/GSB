"""输入发现、JSON 读写与数据集装载。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional

KIND_FILENAMES = {
    "packages": ["packages.json", "package_list.json", "jobs.json", "作业包清单.json", "packages"],
    "terminals": ["terminals.json", "terminal_capabilities.json", "终端能力声明.json", "terminals"],
    "stations": ["stations.json", "station_ledger.json", "edge_stations.json", "边缘站能力台账.json", "stations"],
    "events": ["events.json", "online_events.json", "上线事件序列.json", "events"],
}

KIND_KEYS = {
    "packages": ("packages", "jobs", "items", "data"),
    "terminals": ("terminals", "terminals_capabilities", "items", "data"),
    "stations": ("stations", "edge_stations", "ledger", "items", "data"),
    "events": ("events", "online_events", "sequence", "items", "data"),
}


def write_json(path: str | os.PathLike[str], obj: Any) -> Path:
    """以 UTF-8、LF、固定键序写出 JSON，保证同内容逐字节一致。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return target


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_input_file(input_dir: Path, kind: str) -> Optional[Path]:
    """按约定文件名与关键词在目录中查找某类输入。"""
    for name in KIND_FILENAMES[kind]:
        candidate = input_dir / name
        if candidate.is_file():
            return candidate
    if not input_dir.is_dir():
        return None
    keywords = {
        "packages": ("package", "job", "pkg", "作业包"),
        "terminals": ("terminal", "终端"),
        "stations": ("station", "edge", "ledger", "站"),
        "events": ("event", "online", "上线"),
    }[kind]
    matches: list[Path] = []
    for child in sorted(input_dir.iterdir()):
        if not child.is_file() or child.suffix.lower() != ".json":
            continue
        low = child.name.lower()
        if any(keyword.lower() in low for keyword in keywords):
            matches.append(child)
    return matches[0] if matches else None


def extract_records(doc: Any, kind: str) -> list[dict[str, Any]]:
    if isinstance(doc, list):
        records = doc
    elif isinstance(doc, dict):
        records = None
        for key in KIND_KEYS[kind]:
            if key in doc and isinstance(doc[key], list):
                records = doc[key]
                break
        if records is None:
            raise ValueError(f"无法从 JSON 文档中识别 {kind} 记录列表")
    else:
        raise ValueError(f"{kind} 输入必须是 JSON 数组或含记录数组的对象")
    result: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"{kind} 第 {index} 条记录不是对象")
        result.append(record)
    return result


class Dataset:
    """四类原始输入记录及其来源路径。"""

    def __init__(
        self,
        input_dir: Path,
        packages: list[dict[str, Any]],
        terminals: list[dict[str, Any]],
        stations: list[dict[str, Any]],
        events: list[dict[str, Any]],
        sources: dict[str, Path],
    ):
        self.input_dir = input_dir
        self.packages = packages
        self.terminals = terminals
        self.stations = stations
        self.events = events
        self.sources = sources


def load_dataset(
    input_dir: str | os.PathLike[str],
    packages_path: Optional[str] = None,
    terminals_path: Optional[str] = None,
    stations_path: Optional[str] = None,
    events_path: Optional[str] = None,
) -> Dataset:
    base = Path(input_dir)
    resolved: dict[str, Path] = {}
    overrides = {
        "packages": packages_path,
        "terminals": terminals_path,
        "stations": stations_path,
        "events": events_path,
    }
    records: dict[str, list[dict[str, Any]]] = {}
    for kind, override in overrides.items():
        path = Path(override) if override else find_input_file(base, kind)
        if path is None or not path.is_file():
            raise FileNotFoundError(
                f"缺少{kind}输入文件：请在 {base} 下放置 {KIND_FILENAMES[kind][0]}，或用对应 --{kind}-path 指定"
            )
        resolved[kind] = path
        records[kind] = extract_records(read_json(path), kind)
    return Dataset(base, records["packages"], records["terminals"], records["stations"], records["events"], resolved)
