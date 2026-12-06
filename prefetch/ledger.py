"""可回读的持久化账目：分片时刻、校验、重试、回退与凭证均落盘为 JSON。"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

LEDGER_SCHEMA = "prefetch-ledger/1"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Ledger:
    """账目状态对象；to_dict/from_dict 保证重新载入后逐项恢复。"""

    def __init__(self, param_version: str, seed: int, input_files: Dict[str, str]):
        self.data: Dict[str, Any] = {
            "ledger_schema": LEDGER_SCHEMA,
            "param_version": param_version,
            "seed": seed,
            "created_at_utc": utc_now_iso(),
            "updated_at_utc": utc_now_iso(),
            "input_files": input_files,
            "shards": {},
            "event_log": [],
            "interrupt": None,
            "resume": None,
            "fallbacks": [],
            "final_failures": [],
            "downstream_affected": [],
            "credential": None,
            "acceptance": None,
            "restore_check": None,
        }

    # ---- 基础读写 ----
    def to_dict(self) -> Dict[str, Any]:
        return copy.deepcopy(self.data)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Ledger":
        ledger = cls.__new__(cls)
        ledger.data = copy.deepcopy(data)
        return ledger

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.data["updated_at_utc"] = utc_now_iso()
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        return path

    @classmethod
    def load(cls, path: Path | str) -> "Ledger":
        with open(path, "r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def append_log(self, entry: Dict[str, Any]) -> None:
        self.data["event_log"].append(entry)

    def shard_record(self, shard_id: str) -> Dict[str, Any]:
        return self.data["shards"][shard_id]

    def all_shard_records(self) -> Dict[str, Dict[str, Any]]:
        return self.data["shards"]


def write_ledger_index(ledger_dir: Path, version: str, ledger_path: Path) -> Path:
    """维护账目索引，支持按参数版本发现账目文件。"""
    index_path = ledger_dir / "index.json"
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            index = {"ledger_schema": LEDGER_SCHEMA, "versions": {}}
    else:
        index = {"ledger_schema": LEDGER_SCHEMA, "versions": {}}
    index.setdefault("versions", {})[version] = {
        "param_version": version,
        "ledger_file": str(ledger_path.relative_to(ledger_dir.parent.parent))
        if _is_relative_to(ledger_path, ledger_dir.parent.parent)
        else str(ledger_path),
        "updated_at_utc": utc_now_iso(),
    }
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index_path


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def list_versions(ledger_dir: Path) -> Dict[str, Any]:
    index_path = ledger_dir / "index.json"
    if index_path.exists():
        return json.loads(index_path.read_text(encoding="utf-8"))
    versions = {}
    for path in sorted(ledger_dir.glob("*.json")):
        if path.name == "index.json":
            continue
        versions[path.stem] = {"param_version": path.stem, "ledger_file": str(path)}
    return {"ledger_schema": LEDGER_SCHEMA, "versions": versions}


def restore_equality_check(ledger: Ledger, path: Path | str) -> Dict[str, Any]:
    """写盘后重新载入并逐项比对，证明账目可回读且状态恢复一致。"""
    written = ledger.to_dict()
    reloaded = Ledger.load(path).to_dict()
    same = written == reloaded
    return {
        "ok": same,
        "ledger_path": str(path),
        "shard_record_count": len(reloaded.get("shards", {})),
        "event_log_count": len(reloaded.get("event_log", [])),
        "fallback_count": len(reloaded.get("fallbacks", [])),
        "final_failure_count": len(reloaded.get("final_failures", [])),
        "credential_present": reloaded.get("credential") is not None,
        "diff": None if same else "写前内存状态与重新载入状态不一致",
    }
