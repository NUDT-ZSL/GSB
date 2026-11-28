"""确定性备份集生成器。

按固定种子构造若干“清算流水”样本文件：
- 每个文件由固定大小的数据块组成，逐块登记 CRC32C 与文件级 SHA-256；
- 纠删码（replicated 之外的方案）按条带生成 Reed-Solomon 校验分片，
  镜像方案生成整文件镜像副本，两者均打包存放于 ``_redundancy/``；
- 最后按确定性损坏计划注入“块字节翻转（长度不变）”与长度不符，
  并写出注入描述，供巡检与审计核对。

同一种子重复运行，产出的全部字节与 JSON 记录逐字节一致。
"""

import hashlib
import os
import shutil

from . import manifest, reedsolomon
from .crc32c import crc32c
from .rng import DeterministicRNG

DEFAULT_SEED = 20261129

# 内置示例批次：覆盖多块同损、超限不可恢复、镜像回退、长度不符与完好等情形
SCENARIOS = (
    {
        "file": "pay001.ec.dual.dat",
        "scheme": "erasure_coding",
        "k": 4,
        "m": 2,
        "blocks": 8,
        "partial_last": False,
        "corrupt_blocks": (1, 5, 6, 7),  # 条带0坏1块可恢复，条带1坏3块超限
        "length_mismatch": False,
    },
    {
        "file": "pay002.ec.multi.dat",
        "scheme": "erasure_coding",
        "k": 4,
        "m": 2,
        "blocks": 8,
        "partial_last": False,
        "corrupt_blocks": (0, 2),       # 同一条带同时损坏 2 块，达到上限 m
        "length_mismatch": False,
    },
    {
        "file": "pay003.ec.overlimit.dat",
        "scheme": "erasure_coding",
        "k": 4,
        "m": 2,
        "blocks": 8,
        "partial_last": False,
        "corrupt_blocks": (4, 5, 6),    # 同条带损坏 3 块 > m=2，不可恢复
        "length_mismatch": False,
    },
    {
        "file": "pay004.ec.partial.dat",
        "scheme": "erasure_coding",
        "k": 4,
        "m": 2,
        "blocks": 6,
        "partial_last": True,           # 末块非整块，验证零填充与截断逻辑
        "corrupt_blocks": (5,),         # 仅末块损坏：验证零填充重建后正确截断
        "length_mismatch": False,
    },
    {
        "file": "pay005.mirror.ok.dat",
        "scheme": "replicated",
        "k": 1,
        "m": 1,
        "blocks": 5,
        "partial_last": False,
        "corrupt_blocks": (2,),         # 镜像副本回退
        "length_mismatch": False,
    },
    {
        "file": "pay006.mirror.multi.dat",
        "scheme": "replicated",
        "k": 1,
        "m": 1,
        "blocks": 6,
        "partial_last": False,
        "corrupt_blocks": (0, 1, 3),    # 不同镜像对，各自可回退
        "length_mismatch": False,
    },
    {
        "file": "pay007.ec.truncated.dat",
        "scheme": "erasure_coding",
        "k": 4,
        "m": 2,
        "blocks": 8,
        "partial_last": False,
        "corrupt_blocks": (),
        "length_mismatch": True,        # 截断文件，直接判长度不符
    },
    {
        "file": "pay008.ec.clean.dat",
        "scheme": "erasure_coding",
        "k": 4,
        "m": 2,
        "blocks": 7,
        "partial_last": True,
        "corrupt_blocks": (),
        "length_mismatch": False,       # 完好样本
    },
)


def _scenario_rng(seed, tag):
    return DeterministicRNG(seed).child(tag)


def _build_clean_file(scenario, seed, block_size):
    """生成确定性原始字节，返回 (data, block_crcs, sha256, last_block_size)。"""
    rng = _scenario_rng(seed, "content:" + scenario["file"])
    blocks = []
    block_crcs = []
    digest = hashlib.sha256()
    for block_index in range(scenario["blocks"]):
        if block_index == scenario["blocks"] - 1 and scenario["partial_last"]:
            last_size = block_size // 2
        else:
            last_size = block_size
        block = rng.bytes(last_size)
        blocks.append(block)
        block_crcs.append(crc32c(block))
        digest.update(block)
    return b"".join(blocks), block_crcs, digest.hexdigest()


def _split_blocks(data, block_size, block_count):
    return [
        data[index * block_size : (index + 1) * block_size]
        for index in range(block_count)
    ]


def _build_parity_pack(blocks, block_size, k, m):
    """按条带生成 RS 校验分片并顺序打包，返回 (pack_bytes, parity_crcs)。"""
    pack = bytearray()
    parity_crcs = []
    block_count = len(blocks)
    for stripe_start in range(0, block_count, k):
        stripe = blocks[stripe_start : stripe_start + k]
        padded = [bytes(block).ljust(block_size, b"\x00") for block in stripe]
        while len(padded) < k:  # 末尾不足 k 块的条带用零分片补齐
            padded.append(b"\x00" * block_size)
        all_shards = reedsolomon.encode(padded, m)
        for shard in all_shards[k:]:
            pack.extend(shard)
            parity_crcs.append(crc32c(shard))
    return bytes(pack), parity_crcs


def _inject_bitflips(path, block_size, block_specs, seed, file_name):
    """对指定块做单字节翻转，文件长度保持不变。返回注入明细。"""
    rng = _scenario_rng(seed, "bitflip:" + file_name)
    entries = []
    with open(path, "r+b") as handle:
        for block_index, actual_block_size in block_specs:
            in_block_offset = rng.randrange(0, actual_block_size)
            byte_offset = block_index * block_size + in_block_offset
            handle.seek(byte_offset)
            original = handle.read(1)
            flipped = bytes([original[0] ^ (1 << rng.randrange(0, 8))])
            handle.seek(byte_offset)
            handle.write(flipped)
            entries.append(
                {
                    "block_index": block_index,
                    "byte_offset": byte_offset,
                    "in_block_offset": in_block_offset,
                    "original_byte": original[0],
                    "injected_byte": flipped[0],
                }
            )
    return entries


def generate(seed=DEFAULT_SEED, root="localdata", batch_id=None,
             block_size=manifest.DEFAULT_BLOCK_SIZE, clean=True,
             scenarios=SCENARIOS):
    """生成完整确定性备份批次。

    Returns:
        ``(manifest_dict, corruption_plan_dict, paths_dict)``。
    """
    if batch_id is None:
        batch_id = "batch_seed%d" % seed
    base = manifest.backup_dir(root, batch_id)
    if clean and os.path.isdir(manifest.batch_dir(root, batch_id)):
        shutil.rmtree(manifest.batch_dir(root, batch_id))
    manifest.ensure_dir(os.path.join(base, "_redundancy"))
    manifest.ensure_dir(manifest.records_dir(root, batch_id))

    manifest_entries = []
    plan_entries = []
    for scenario in scenarios:
        data, block_crcs, sha256_hex = _build_clean_file(
            scenario, seed, block_size
        )
        file_path = manifest.data_path(root, batch_id, scenario["file"])
        with open(file_path, "wb") as handle:
            handle.write(data)

        entry = {
            "file_name": scenario["file"],
            "protection": {
                "scheme": scenario["scheme"],
                "k": scenario["k"],
                "m": scenario["m"],
            },
            "block_size": block_size,
            "block_count": scenario["blocks"],
            "length": len(data),
            "last_block_size": len(data) - (scenario["blocks"] - 1) * block_size,
            "block_crc32c": block_crcs,
            "sha256": sha256_hex,
            "stripe_count": (scenario["blocks"] + scenario["k"] - 1)
            // scenario["k"],
        }

        blocks = _split_blocks(data, block_size, scenario["blocks"])
        if scenario["scheme"] == "erasure_coding":
            pack_bytes, parity_crcs = _build_parity_pack(
                blocks, block_size, scenario["k"], scenario["m"]
            )
            pack_path = manifest.parity_pack_path(
                root, batch_id, scenario["file"]
            )
            with open(pack_path, "wb") as handle:
                handle.write(pack_bytes)
            entry["parity_pack"] = os.path.relpath(pack_path, base)
            entry["parity_crc32c"] = parity_crcs
        else:
            pack_path = manifest.mirror_pack_path(
                root, batch_id, scenario["file"]
            )
            with open(pack_path, "wb") as handle:
                handle.write(data)
            entry["mirror_pack"] = os.path.relpath(pack_path, base)
            entry["mirror_crc32c"] = list(block_crcs)

        plan = {
            "file_name": scenario["file"],
            "bitflip_blocks": [],
            "length_mismatch": None,
        }
        if scenario["corrupt_blocks"]:
            block_specs = [
                (
                    block_index,
                    entry["last_block_size"]
                    if block_index == scenario["blocks"] - 1
                    else block_size,
                )
                for block_index in scenario["corrupt_blocks"]
            ]
            plan["bitflip_blocks"] = _inject_bitflips(
                file_path,
                block_size,
                block_specs,
                seed,
                scenario["file"],
            )
        if scenario["length_mismatch"]:
            expected_length = os.path.getsize(file_path)
            truncated_length = expected_length - block_size
            with open(file_path, "r+b") as handle:
                handle.truncate(truncated_length)
            plan["length_mismatch"] = {
                "expected_length": expected_length,
                "actual_length": truncated_length,
            }
        plan_entries.append(plan)
        manifest_entries.append(entry)

    manifest_doc = {
        "schema_version": manifest.SCHEMA_VERSION,
        "batch_id": batch_id,
        "seed": seed,
        "block_size": block_size,
        "files": manifest_entries,
    }
    plan_doc = {
        "schema_version": manifest.SCHEMA_VERSION,
        "batch_id": batch_id,
        "seed": seed,
        "files": plan_entries,
    }
    manifest.dump_json(
        manifest_doc, manifest.manifest_path(root, batch_id)
    )
    manifest.dump_json(
        plan_doc, manifest.corruption_plan_path(root, batch_id)
    )
    paths = {
        "manifest": manifest.manifest_path(root, batch_id),
        "corruption_plan": manifest.corruption_plan_path(root, batch_id),
        "backup_dir": base,
        "records_dir": manifest.records_dir(root, batch_id),
    }
    return manifest_doc, plan_doc, paths
