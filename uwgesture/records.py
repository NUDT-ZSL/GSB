"""逐帧关节记录的检索与画面提取（业务要求 8）。"""

from __future__ import annotations

import json
import os
import shutil

from .errors import InputError


def load_records(run_dir: str) -> list:
    path = os.path.join(run_dir, "joints.jsonl")
    if not os.path.isfile(path):
        raise InputError("run_dir", f"结果目录缺少关节记录文件：{path}")
    records = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def query_records(
    run_dir: str,
    gesture: str | None = None,
    frame: int | None = None,
    low_visibility: bool = False,
    extract_dir: str | None = None,
) -> list:
    """按手势类别、帧号或可见度不足条件检索记录，可选取出对应画面。"""
    records = load_records(run_dir)
    matched = []
    for rec in records:
        if gesture is not None and rec["gesture"] != gesture:
            continue
        if frame is not None and rec["frame"] != frame:
            continue
        if low_visibility and rec["visibility_ok"]:
            continue
        matched.append(rec)
    if extract_dir:
        os.makedirs(extract_dir, exist_ok=True)
        copied = set()
        for rec in matched:
            src = rec["frame_path"]
            if src in copied or not os.path.isfile(src):
                continue
            shutil.copy2(src, os.path.join(extract_dir, os.path.basename(src)))
            copied.add(src)
    return matched
