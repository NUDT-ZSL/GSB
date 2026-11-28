"""逐文件逐块 CRC32C 巡检。

状态口径（与业务要求一一对应）：
- ``ok``：长度一致且所有块 CRC32C 与清单一致；
- ``length_mismatch``：实际长度与清单不符，直接判定，不进入逐块比对；
- ``corrupted``：长度一致，但存在块级 CRC32C 不一致。
"""

import hashlib
import os

from . import manifest
from .crc32c import crc32c


def inspect_file(file_entry, root, batch_id):
    """对单个文件执行巡检，返回结构化巡检结论（不落盘）。"""
    file_name = file_entry["file_name"]
    block_size = file_entry["block_size"]
    expected_length = file_entry["length"]
    path = manifest.data_path(root, batch_id, file_name)

    result = {
        "batch_id": batch_id,
        "file_name": file_name,
        "protection": file_entry["protection"],
        "block_size": block_size,
        "block_count": file_entry["block_count"],
        "expected_length": expected_length,
        "actual_length": None,
        "status": None,
        "corrupted_blocks": [],
        "expected_sha256": file_entry["sha256"],
        "actual_sha256": None,
    }

    actual_length = _file_size(path)
    result["actual_length"] = actual_length
    if actual_length != expected_length:
        result["status"] = manifest.STATUS_LENGTH_MISMATCH
        return result

    digest = hashlib.sha256()
    expected_crcs = file_entry["block_crc32c"]
    k = file_entry["protection"]["k"]
    with open(path, "rb") as handle:
        for block_index in range(file_entry["block_count"]):
            block = handle.read(block_size)
            if not block:
                break
            digest.update(block)
            actual_crc = crc32c(block)
            if actual_crc != expected_crcs[block_index]:
                result["corrupted_blocks"].append(
                    {
                        "block_index": block_index,
                        "stripe_index": manifest.stripe_of_block(block_index, k),
                        "byte_offset": manifest.block_offset(
                            block_index, block_size
                        ),
                        "expected_crc32c": expected_crcs[block_index],
                        "actual_crc32c": actual_crc,
                    }
                )
    result["actual_sha256"] = digest.hexdigest()
    result["status"] = (
        manifest.STATUS_CORRUPTED
        if result["corrupted_blocks"]
        else manifest.STATUS_OK
    )
    return result


def _file_size(path):
    if not os.path.exists(path):
        return None
    return os.path.getsize(path)


def inspect_all(manifest_doc, root, batch_id):
    """对清单内全部文件按确定性顺序巡检。"""
    return [
        inspect_file(entry, root, batch_id)
        for entry in manifest_doc["files"]
    ]
