"""逐字节摘要与凭证汇总值计算。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterable, Tuple


def sha256_bytes(data: bytes) -> str:
    """返回字节串的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str, chunk_size: int = 1 << 20) -> str:
    """逐块重算文件的 SHA-256，避免一次性读入大分片。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def canonical_summary(param_version: str, items: Iterable[Tuple[str, str]]) -> str:
    """计算完整性凭证的摘要汇总值。

    汇总规则固定为：
    ``sha256(param_version + "\\n" + 每个就绪分片的 "shard_id:digest\\n"，按 shard_id 升序)``。
    独立校验方只需凭证、清单与本地分片字节即可重算。
    """
    digest = hashlib.sha256()
    digest.update(param_version.encode("utf-8"))
    digest.update(b"\n")
    for shard_id, shard_digest in sorted(items, key=lambda item: item[0]):
        digest.update(shard_id.encode("utf-8"))
        digest.update(b":")
        digest.update(shard_digest.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def sha256_json_file(path: Path | str) -> str:
    return sha256_file(path)
