"""LSN 表示与确定性序列化工具。"""

import hashlib
import json


def format_lsn(value):
    """按 PostgreSQL 风格 XXXXXXXX/XXXXXXXX 渲染，同时保留十进制信息。"""
    if value is None:
        return "NULL"
    high = (int(value) >> 32) & 0xFFFFFFFF
    low = int(value) & 0xFFFFFFFF
    return f"{high:08X}/{low:08X}"


def canonical_json_bytes(obj):
    """确定性 JSON 字节：键排序、固定分隔符、不转义非 ASCII。"""
    text = json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return text.encode("utf-8")


def canonical_json_line(obj):
    """jsonl 单行（末尾换行），用于账目条目逐字节稳定性。"""
    return canonical_json_bytes(obj) + b"\n"


def fingerprint(obj):
    """对任意可 JSON 化对象计算稳定指纹（sha256 前 16 位）。"""
    digest = hashlib.sha256(canonical_json_bytes(obj)).hexdigest()
    return digest[:16]


def fingerprint_bytes(raw_bytes):
    return hashlib.sha256(raw_bytes).hexdigest()[:16]


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)
