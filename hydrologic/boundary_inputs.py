"""第 6 条五类边界输入：空、单对象、纯空白、键名中间截断、同名键连续三次以上。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import config


def build_boundary_cases() -> list[dict[str, Any]]:
    single = (
        '{"well_id":"W-BOUND-1","sample_time":"2026-12-09T10:00:00+08:00",'
        '"water_level":11.25,"lab_items":{"氨氮":0.33,"COD":10.5},'
        '"flag":true,"note":"单对象边界"}'
    ).encode("utf-8")
    truncated_key = (
        '{"well_id":"W-BOUND-T","sample_time":"2026-12-09T10:05:00+08:00","water_lev'
    ).encode("utf-8")
    triple_dup = (
        '{"well_id":"W-BOUND-D",'
        '"water_level":1.0,"water_level":2.0,"water_level":3.0,'
        '"lab_items":{"COD":1.1,"COD":2.2,"COD":3.3,"COD":4.4},'
        '"end":true}'
    ).encode("utf-8")

    cases = [
        {
            "case_id": "empty",
            "filename": "empty.bin",
            "description": "空输入（0 字节）",
            "data": b"",
            "expect": {"top_candidates": 0, "objects": 0, "keys": 0, "dropped_keys": 0, "errors": 0},
        },
        {
            "case_id": "single_object",
            "filename": "single_object.bin",
            "description": "仅含单个观测对象（含多字节键与嵌套对象）",
            "data": single,
            "expect": {"top_candidates": 1, "objects": 2, "keys": 8, "dropped_keys": 0, "errors": 0},
        },
        {
            "case_id": "whitespace_only",
            "filename": "whitespace_only.bin",
            "description": "仅由空格/制表/换行/回车组成",
            "data": b"   \n\t\r\n  \t ",
            "expect": {"top_candidates": 0, "objects": 0, "keys": 0, "dropped_keys": 0, "errors": 0},
        },
        {
            "case_id": "truncated_key_midname",
            "filename": "truncated_key_midname.bin",
            "description": "末尾截断在键名 water_level 中间（残段 water_lev，无闭合引号）",
            "data": truncated_key,
            "expect": {
                "top_candidates": 1,
                "top_truncated": 1,
                "objects": 1,
                "keys": 3,
                "dropped_keys": 0,
                "errors": 1,
                "error_category": config.TRUNCATED_KEY_CATEGORY,
                "partial_key_name": "water_lev",
            },
        },
        {
            "case_id": "triple_consecutive_duplicate",
            "filename": "triple_consecutive_duplicate.bin",
            "description": "同一对象内同名键连续出现三次（顶层 water_level 三次、嵌套 COD 四次）",
            "data": triple_dup,
            "expect": {
                "top_candidates": 1,
                "objects": 2,
                "keys": 10,
                "dropped_keys": 5,
                "retained_keys": 5,
                "errors": 0,
            },
        },
    ]
    return cases


def write_boundary_files(out_dir: Any = config.BOUNDARY_DIR) -> list[dict[str, Any]]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_cases = []
    for case in build_boundary_cases():
        path = out_dir / case["filename"]
        path.write_bytes(case["data"])
        manifest_cases.append(
            {
                "case_id": case["case_id"],
                "filename": case["filename"],
                "description": case["description"],
                "bytes": len(case["data"]),
                "expect": case["expect"],
            }
        )
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps({"cases": manifest_cases}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return build_boundary_cases()
