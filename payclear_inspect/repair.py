"""受损数据块重建：条带纠删（Reed-Solomon）与镜像副本回退。

关键约束：
- 仅在健康分片足够时重建，超过可恢复上限的条带整体标记为不可恢复，
  保持受损字节原样，绝不用猜测数据填充；
- 条带之间互不影响，单个条带失败不阻断其他条带；
- 重建后立即重算块级 CRC32C 与文件级 SHA-256，与备份清单核对。
"""

from . import inspector, manifest, reedsolomon
from .crc32c import crc32c


def _read_block(path, block_index, block_size):
    with open(path, "rb") as handle:
        handle.seek(block_index * block_size)
        return handle.read(block_size)


def _read_pack_shard(pack_path, shard_index, block_size):
    with open(pack_path, "rb") as handle:
        handle.seek(shard_index * block_size)
        return handle.read(block_size)


def _write_block(path, block_index, block_size, data):
    with open(path, "r+b") as handle:
        handle.seek(block_index * block_size)
        handle.write(data)


def repair_file(file_entry, inspection, root, batch_id):
    """对单个已巡检文件执行修复，返回修复记录（含修复后复检结论）。"""
    scheme = file_entry["protection"]["scheme"]
    block_size = file_entry["block_size"]
    record = {
        "batch_id": batch_id,
        "file_name": file_entry["file_name"],
        "scheme": scheme,
        "inspection_status": inspection["status"],
        "corrupted_block_count": len(inspection["corrupted_blocks"]),
        "stripe_results": [],
        "block_repairs": [],
        "repaired_block_count": 0,
        "failed_block_count": 0,
        "outcome": None,
        "final_inspection": None,
    }

    if inspection["status"] == manifest.STATUS_LENGTH_MISMATCH:
        record["length_mismatch"] = {
            "expected_length": inspection["expected_length"],
            "actual_length": inspection["actual_length"],
        }
        record["failed_block_count"] = record["corrupted_block_count"]
        record["outcome"] = manifest.OUTCOME_FAILED
        record["final_inspection"] = {
            "status": manifest.STATUS_LENGTH_MISMATCH,
            "block_crc_match": False,
            "sha256_match": False,
            "remaining_corrupted_blocks": [],
        }
        return record

    if scheme == "replicated":
        _repair_replicated(file_entry, inspection, record, root, batch_id)
    else:
        _repair_erasure(file_entry, inspection, record, root, batch_id)

    final = inspector.inspect_file(file_entry, root, batch_id)
    block_crc_match = (
        final["status"] != manifest.STATUS_LENGTH_MISMATCH
        and not final["corrupted_blocks"]
    )
    sha_match = final["actual_sha256"] == file_entry["sha256"]
    record["final_inspection"] = {
        "status": final["status"],
        "actual_sha256": final["actual_sha256"],
        "expected_sha256": file_entry["sha256"],
        "block_crc_match": block_crc_match,
        "sha256_match": sha_match,
        "remaining_corrupted_blocks": [
            block["block_index"] for block in final["corrupted_blocks"]
        ],
    }
    record["outcome"] = _decide_outcome(inspection, record, block_crc_match)
    return record


def _decide_outcome(inspection, record, block_crc_match):
    if inspection["status"] == manifest.STATUS_OK:
        return manifest.OUTCOME_FULLY_RECOVERED
    if block_crc_match and record["failed_block_count"] == 0:
        return manifest.OUTCOME_FULLY_RECOVERED
    if record["repaired_block_count"] > 0:
        return manifest.OUTCOME_PARTIALLY_RECOVERED
    return manifest.OUTCOME_FAILED


def _repair_replicated(file_entry, inspection, record, root, batch_id):
    block_size = file_entry["block_size"]
    data_path = manifest.data_path(root, batch_id, file_entry["file_name"])
    mirror_path = manifest.mirror_pack_path(root, batch_id, file_entry["file_name"])
    mirror_crcs = file_entry["mirror_crc32c"]
    for damaged in inspection["corrupted_blocks"]:
        block_index = damaged["block_index"]
        mirror_block = _read_block(mirror_path, block_index, block_size)

        stripe_info = {
            "stripe_index": block_index,
            "method": manifest.METHOD_MIRROR,
            "missing_block_indices": [block_index],
            "healthy_shard_count": None,
            "required_healthy_shards": 1,
            "recoverable": False,
            "failure_reason": None,
        }
        if crc32c(mirror_block) != mirror_crcs[block_index]:
            stripe_info["failure_reason"] = (
                "镜像副本块 CRC32C 与清单不一致，镜像回退不可用"
            )
            record["failed_block_count"] += 1
            record["block_repairs"].append(
                _block_repair_entry(
                    block_index, stripe_info["stripe_index"],
                    manifest.METHOD_MIRROR, False,
                    stripe_info["failure_reason"],
                )
            )
            record["stripe_results"].append(stripe_info)
            continue
        _write_block(data_path, block_index, block_size, mirror_block)
        stripe_info["recoverable"] = True
        stripe_info["healthy_shard_count"] = 1
        record["repaired_block_count"] += 1
        record["block_repairs"].append(
            _block_repair_entry(
                block_index, stripe_info["stripe_index"],
                manifest.METHOD_MIRROR, True, None,
            )
        )
        record["stripe_results"].append(stripe_info)


def _repair_erasure(file_entry, inspection, record, root, batch_id):
    block_size = file_entry["block_size"]
    k = file_entry["protection"]["k"]
    m = file_entry["protection"]["m"]
    block_count = file_entry["block_count"]
    data_path = manifest.data_path(root, batch_id, file_entry["file_name"])
    pack_path = manifest.parity_pack_path(root, batch_id, file_entry["file_name"])
    parity_crcs = file_entry["parity_crc32c"]

    damaged_by_stripe = {}
    for damaged in inspection["corrupted_blocks"]:
        damaged_by_stripe.setdefault(damaged["stripe_index"], []).append(
            damaged["block_index"]
        )

    for stripe_index in sorted(damaged_by_stripe):
        stripe_blocks = list(
            range(stripe_index * k, min((stripe_index + 1) * k, block_count))
        )
        missing_local = [index - stripe_index * k for index in damaged_by_stripe[stripe_index]]
        shards = [None] * (k + m)
        bad_parity = []
        bad_data = []

        # 末条带不足 k 个真实块时，生成器以零分片补齐；这些零分片是已知
        # 健康分片，参与重建计数与线性组合。
        for local_index in range(len(stripe_blocks), k):
            shards[local_index] = b"\x00" * block_size

        for local_index, global_index in enumerate(stripe_blocks):
            if global_index in damaged_by_stripe[stripe_index]:
                continue
            block = _read_block(data_path, global_index, block_size)
            if crc32c(block) == file_entry["block_crc32c"][global_index]:
                shards[local_index] = block.ljust(block_size, b"\x00")
            else:
                # 巡检未登记但复检发现不一致：视为不可信分片，显式留空，
                # 由后续健康分片计数与 UnrecoverableError 统一兜底。
                bad_data.append(global_index)

        for parity_index in range(m):
            global_parity_index = stripe_index * m + parity_index
            shard = _read_pack_shard(pack_path, global_parity_index, block_size)
            if crc32c(shard) == parity_crcs[global_parity_index]:
                shards[k + parity_index] = shard
            else:
                bad_parity.append(parity_index)

        healthy_count = sum(1 for shard in shards if shard is not None)
        stripe_info = {
            "stripe_index": stripe_index,
            "method": manifest.METHOD_ERASURE,
            "missing_block_indices": damaged_by_stripe[stripe_index],
            "healthy_shard_count": healthy_count,
            "required_healthy_shards": k,
            "recoverable": False,
            "failure_reason": None,
        }
        if bad_parity:
            stripe_info["bad_parity_indices"] = bad_parity
        if bad_data:
            stripe_info["bad_data_indices"] = bad_data

        try:
            recovered = reedsolomon.reconstruct(
                shards, missing_local, k, m, stripe_index=stripe_index
            )
        except reedsolomon.UnrecoverableError as exc:
            stripe_info["failure_reason"] = str(exc)
            record["stripe_results"].append(stripe_info)
            for global_index in damaged_by_stripe[stripe_index]:
                record["failed_block_count"] += 1
                record["block_repairs"].append(
                    _block_repair_entry(
                        global_index, stripe_index,
                        manifest.METHOD_ERASURE, False, str(exc),
                    )
                )
            continue

        for local_index, shard in recovered.items():
            global_index = stripe_index * k + local_index
            actual_size = _actual_block_size(file_entry, global_index)
            _write_block(
                data_path, global_index, block_size, shard[:actual_size]
            )
            record["repaired_block_count"] += 1
            record["block_repairs"].append(
                _block_repair_entry(
                    global_index, stripe_index,
                    manifest.METHOD_ERASURE, True, None,
                )
            )
        stripe_info["recoverable"] = True
        record["stripe_results"].append(stripe_info)


def _actual_block_size(file_entry, block_index):
    if block_index < file_entry["block_count"] - 1:
        return file_entry["block_size"]
    return file_entry["last_block_size"]


def _block_repair_entry(block_index, stripe_index, method, success, reason):
    return {
        "block_index": block_index,
        "stripe_index": stripe_index,
        "method": method,
        "success": success,
        "failure_reason": reason,
    }
