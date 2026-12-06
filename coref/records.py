# -*- coding: utf-8 -*-
"""消解记录持久化：按段落版本写入本地记录文件，支持重跑一致性判定。"""

import hashlib
import json
import os
from datetime import datetime


def content_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def result_hash(result):
    blob = json.dumps(result, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class RecordStore:
    def __init__(self, path):
        self.path = path
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                self.data = json.load(fh)
        else:
            self.data = {"paragraphs": {}}

    def update(self, paragraph_id, version, c_hash, result):
        """写入一段的消解结果，返回一致性判定。"""
        r_hash = result_hash(result)
        now = datetime.now().isoformat(timespec="seconds")
        paragraphs = self.data["paragraphs"]
        old = paragraphs.get(paragraph_id)
        if old is None:
            status = "首次记录"
        elif old["content_hash"] != c_hash:
            status = "内容已变化，已更新记录"
        elif old["result_hash"] == r_hash:
            status = "内容未变化，结果一致"
        else:
            status = "内容未变化，结果不一致"
        entry = {
            "paragraph_id": paragraph_id,
            "version": version,
            "content_hash": c_hash,
            "result_hash": r_hash,
            "consistency": status,
            "updated_at": now,
            "result": result,
        }
        paragraphs[paragraph_id] = entry
        return status

    def save(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
