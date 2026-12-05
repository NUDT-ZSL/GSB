"""解析结果持久化快照：修订前保存、修订后加载比对。"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

from .util import dump_json, load_json, sha256_file

SNAPSHOT_SCHEMA = "lightcue.snapshot/v1"


def save_snapshot(path: str, result: Dict[str, Any], *,
                  label: str, input_dir: Optional[str] = None,
                  extra_meta: Optional[Dict[str, Any]] = None) -> str:
    meta: Dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "label": label,
        "result_schema": result.get("schema"),
        "stats": result.get("stats"),
    }
    if input_dir:
        meta["input_sha256"] = {
            name: sha256_file(os.path.join(input_dir, name))
            for name in ("cues.json", "fixtures.json", "assets.json")
            if os.path.exists(os.path.join(input_dir, name))
        }
    if extra_meta:
        meta.update(extra_meta)
    dump_json(path, {"schema": SNAPSHOT_SCHEMA, "meta": meta, "result": result})
    return path


def load_snapshot(path: str) -> Dict[str, Any]:
    payload = load_json(path)
    if payload.get("schema") == SNAPSHOT_SCHEMA:
        return payload
    if isinstance(payload.get("meta"), dict) and "result" in payload:
        payload["schema"] = SNAPSHOT_SCHEMA
        return payload
    # 兼容直接保存的裸 ParseResult
    return {"schema": SNAPSHOT_SCHEMA,
            "meta": {"schema": SNAPSHOT_SCHEMA, "label": "raw"},
            "result": payload}


def load_result(path: str) -> Dict[str, Any]:
    return load_snapshot(path)["result"]
