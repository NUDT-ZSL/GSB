"""边界样本注入与边界校验。

注入只作用于生成器产出的工作区副本：修改样本文件或预算声明参数，
不修改任何源码。支持三类边界故障：

- ``hash_mismatch``：覆写分片字节但保留原声明哈希；
- ``shape_mismatch``：改写配置层维度，使其与分片形状元数据不一致；
- ``budget_override``：通过参数压小显存预算，制造超预算不可驻留。
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .jsonio import read_json, write_json


def copy_workspace(source: str | Path, destination: str | Path) -> Path:
    destination = Path(destination)
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)
    return destination


def inject_hash_mismatch(
    workspace: str | Path, version: str, shard_index: int
) -> dict:
    """覆写目标分片首字节，声明哈希保持不变，制造 HASH_MISMATCH。"""

    workspace = Path(workspace)
    manifest_path = workspace / "artifacts" / version / "manifest.json"
    manifest = read_json(manifest_path)
    target = next(
        shard
        for shard in manifest["shards"]
        if shard["shard_index"] == shard_index
    )
    shard_path = workspace / "artifacts" / version / target["file"]
    data = bytearray(shard_path.read_bytes())
    data[0] = (data[0] + 1) % 256
    shard_path.write_bytes(bytes(data))
    result = {
        "type": "hash_mismatch",
        "version": version,
        "shard_index": shard_index,
        "file": str(shard_path),
        "declared_hash_unchanged": target["declared_hash"],
    }
    write_json(workspace / "injection.json", result)
    return result


def inject_shape_mismatch(
    workspace: str | Path, version: str, shard_index: int
) -> dict:
    """改写配置层维度，与分片清单中的形状真值不一致。"""

    workspace = Path(workspace)
    config_path = workspace / "artifacts" / version / "config.json"
    config = read_json(config_path)
    original_shape = list(config["layers"][shard_index]["shape"])
    mutated = [original_shape[0] + 1, *original_shape[1:]]
    config["layers"][shard_index]["shape"] = mutated
    write_json(config_path, config)
    result = {
        "type": "shape_mismatch",
        "version": version,
        "shard_index": shard_index,
        "declared_config_shape": mutated,
        "observed_manifest_shape": original_shape,
    }
    write_json(workspace / "injection.json", result)
    return result


def inject_budget_override(workspace: str | Path, budget_bytes: int) -> dict:
    """以参数方式压小预算声明，制造 BUDGET_EXCEEDED。"""

    workspace = Path(workspace)
    budget = read_json(workspace / "budget.json")
    original = int(budget["budget_bytes"])
    budget["budget_bytes"] = int(budget_bytes)
    write_json(workspace / "budget.json", budget)
    result = {
        "type": "budget_override",
        "original_budget_bytes": original,
        "injected_budget_bytes": int(budget_bytes),
    }
    write_json(workspace / "injection.json", result)
    return result


def apply_injection_spec(workspace: str | Path, spec: dict) -> dict:
    """根据 JSON 规格执行单条注入，规格来自样本文件而非源码常量。"""

    fault_type = spec["type"]
    if fault_type == "hash_mismatch":
        return inject_hash_mismatch(
            workspace, spec["version"], int(spec["shard_index"])
        )
    if fault_type == "shape_mismatch":
        return inject_shape_mismatch(
            workspace, spec["version"], int(spec["shard_index"])
        )
    if fault_type == "budget_override":
        return inject_budget_override(workspace, int(spec["budget_bytes"]))
    raise ValueError(f"不支持的注入类型: {fault_type}")
