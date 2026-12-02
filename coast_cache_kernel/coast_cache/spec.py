"""全局确定性规格：常量、缓存键构造、事件序列指纹与时间工具。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

# 固定随机种子：同一种子重复生成必须逐字节一致。
SEED = 20261203

REGION_COUNT = 6
TERMINAL_COUNT = 8
FEATURE_DIM = 8

REGION_CODES = [f"R{index:02d}" for index in range(1, REGION_COUNT + 1)]
TERMINAL_IDS = [f"T{index:02d}" for index in range(1, TERMINAL_COUNT + 1)]

# 缓存内核容量（条目数）与绝对 TTL（模拟秒）。容量小于区域数，保证 LRU 驱逐发生。
CACHE_CAPACITY = 4
TTL_SECONDS = 240.0
SPAN_SECONDS = 1800.0

FEATURE_VERSION = "fv-8d-v1"

INITIAL_MODEL_VERSION = "mv-2025-01"
MODEL_VERSIONS = ["mv-2025-01", "mv-2025-07", "mv-2025-11"]

# 变化等级：0 稳定 / 1 轻度 / 2 中度 / 3 严重。
LEVEL_LABELS = {
    0: "L0_STABLE",
    1: "L1_MINOR_CHANGE",
    2: "L2_MODERATE_CHANGE",
    3: "L3_SEVERE_CHANGE",
}

BUSINESS_CODE_OK = "OK"
BUSINESS_CODE_MISS_FILL = "OK_MISS_FILL"
BUSINESS_CODE_DIVERGE = "E_DIVERGE"

REASON_CAPACITY = "capacity"
REASON_TTL = "ttl"
REMOVAL_VERSION_INVALIDATION = "version_invalidation"

# 模拟时间基准（固定，不读取系统时钟，保证输出可复现）。
TIME_BASE = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone(timedelta(hours=8)))


def time_iso(timestamp_seconds: float) -> str:
    """把模拟秒数转换为固定基准下的带时区 ISO 时间串。"""
    moment = TIME_BASE + timedelta(seconds=float(timestamp_seconds))
    return moment.isoformat(timespec="milliseconds")


def cache_key(region_code: str, model_version: str) -> str:
    """按区域编码与模型版本联合构造唯一缓存键。

    同一区域同一版本永远得到同一字符串；任一维度不同则键不同。
    """
    return f"shoreline|{region_code}|{model_version}"


def parse_cache_key(key: str) -> tuple[str, str]:
    """解析 cache_key，返回 (region_code, model_version)。"""
    prefix, region_code, model_version = key.split("|", 2)
    if prefix != "shoreline":
        raise ValueError(f"非法缓存键前缀: {key!r}")
    return region_code, model_version


def key_hash(key: str) -> str:
    """缓存键的短指纹，用于分布摘要与诊断展示。"""
    return "k" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def canonical_json_bytes(obj: object) -> bytes:
    """规范化 JSON 字节（排序键、紧凑分隔），用于事件序列指纹。"""
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return payload.encode("utf-8")


def event_sequence_hash(events: list[dict]) -> str:
    """模型版本事件序列的 SHA-256 指纹；持久化恢复只接受匹配的序列。"""
    return "sha256:" + hashlib.sha256(canonical_json_bytes(events)).hexdigest()


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def write_json(path: str, obj: object) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_jsonl(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            handle.write("\n")


def read_jsonl(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows
