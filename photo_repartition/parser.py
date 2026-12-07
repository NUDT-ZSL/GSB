"""照片副本元数据解析器（业务要求 1）。

元数据文件每行一条记录，字段用 ``|`` 分隔，顺序固定为：

    文件路径 | 副本尺寸字节数 | 拍摄日期 | 目录标签

解析过程不会因为单行错误而中断，所有问题行按行号汇总到拒绝清单。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from .config import EXPECTED_FIELDS, FIELD_SEPARATOR
from .models import ParseResult, RejectedLine, ReplicaRecord


def replica_id_for_path(file_path: str) -> str:
    """由文件路径确定性派生稳定的副本标识。"""

    digest = hashlib.sha256(file_path.strip().encode("utf-8")).hexdigest()
    return digest[:16]


def _build_record(parts: list[str]) -> ReplicaRecord:
    file_path = parts[0].strip()
    size_text = parts[1].strip()
    shot_date = parts[2].strip()
    directory_label = parts[3].strip()
    try:
        size_bytes = int(size_text)
    except ValueError as exc:
        raise ValueError(f"尺寸不是整数: {size_text!r}") from exc
    if size_bytes <= 0:
        raise ValueError(f"尺寸必须为正整数，实际为: {size_bytes}")
    return ReplicaRecord(
        replica_id=replica_id_for_path(file_path),
        file_path=file_path,
        size_bytes=size_bytes,
        shot_date=shot_date,
        directory_label=directory_label,
    )


def parse_metadata(path: str | Path) -> ParseResult:
    """逐行解析元数据文件，返回不可变记录集合与拒绝清单。"""

    metadata_path = Path(path)
    accepted: list[ReplicaRecord] = []
    rejected: list[RejectedLine] = []

    with metadata_path.open("r", encoding="utf-8", newline="") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            line = raw_line.rstrip("\n").rstrip("\r")
            if not line.strip():
                rejected.append(
                    RejectedLine(line_number=line_number, raw_line=line, reason="空行")
                )
                continue
            parts = line.split(FIELD_SEPARATOR)
            if len(parts) != EXPECTED_FIELDS or any(part.strip() == "" for part in parts):
                rejected.append(
                    RejectedLine(
                        line_number=line_number,
                        raw_line=line,
                        reason=f"字段缺失或字段数不为 {EXPECTED_FIELDS}",
                    )
                )
                continue
            try:
                record = _build_record(parts)
            except ValueError as exc:
                rejected.append(
                    RejectedLine(line_number=line_number, raw_line=line, reason=str(exc))
                )
                continue
            accepted.append(record)

    return ParseResult(accepted=tuple(accepted), rejected=tuple(rejected))


def find_duplicate_replica_ids(records: tuple[ReplicaRecord, ...]) -> dict[str, list[str]]:
    """检测重复副本标识，返回标识到重复文件路径列表的映射。"""

    paths_by_id: dict[str, list[str]] = {}
    for record in records:
        paths_by_id.setdefault(record.replica_id, []).append(record.file_path)
    return {
        replica_id: paths
        for replica_id, paths in paths_by_id.items()
        if len(paths) > 1
    }
