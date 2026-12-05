"""固定种子的确定性制品与推理请求生成器。

所有随机量来自 :class:`numpy.random.Generator`（PCG64）与显式种子；
不使用当前时间、进程号或字典遍历顺序。重复以同一种子调用会得到
逐字节一致的分片内容、清单、特征映射、请求序列与内嵌真值。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

from .hashing import audit_bytes
from .jsonio import write_json

DEFAULT_VERSIONS = (
    # 版本号, 谱系父版本, 分片数, 就绪探测结果
    ("1.0.0", None, 2, True),
    ("1.4.0", "1.0.0", 3, True),
    ("2.0.0", "1.4.0", 3, True),
    ("2.1.0", "2.0.0", 4, False),
)


def _seeded_rng(seed: int, *parts: int) -> np.random.Generator:
    """由主种子与层级编号派生彼此独立、跨运行稳定的 RNG。"""

    stream = np.random.SeedSequence([int(seed), *[int(part) for part in parts]])
    return np.random.Generator(np.random.PCG64(stream))


def _layer_shape(rng: np.random.Generator) -> list[int]:
    return [int(rng.integers(2, 16)), int(rng.integers(2, 16))]


def generate_workspace(
    root: str | Path,
    seed: int = 20261206,
    versions: tuple[tuple[str, str | None, int, bool], ...] = DEFAULT_VERSIONS,
    requests_per_version: int = 3,
    *,
    reset: bool = True,
) -> dict:
    """在 ``root`` 下生成完整本地样本工作区并返回内嵌真值。"""

    root = Path(root)
    if reset and root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    ground_truth: dict = {
        "seed": int(seed),
        "lineage": {},
        "shards": {},
        "shapes": {},
        "requests": [],
        "readiness": {},
    }

    for version_index, (version, parent, shard_count, ready) in enumerate(versions):
        version_dir = root / "artifacts" / version
        shard_dir = version_dir / "shards"
        shard_dir.mkdir(parents=True, exist_ok=True)

        config_layers: list[dict] = []
        manifest_shards: list[dict] = []
        ground_truth["lineage"][version] = parent
        ground_truth["shapes"][version] = {}
        ground_truth["shards"][version] = {}
        ground_truth["readiness"][version] = bool(ready)

        for shard_index in range(shard_count):
            rng = _seeded_rng(seed, version_index, shard_index)
            shape = _layer_shape(rng)
            layer = f"dense_{shard_index}"
            byte_count = int(rng.integers(512, 2048))
            payload = rng.integers(0, 256, size=byte_count, dtype=np.uint8).tobytes()
            audit = audit_bytes(payload)

            shard_name = f"shard_{shard_index:02d}.bin"
            (shard_dir / shard_name).write_bytes(payload)

            config_layers.append({"layer": layer, "shape": list(shape)})
            manifest_shards.append(
                {
                    "shard_index": shard_index,
                    "file": f"shards/{shard_name}",
                    "byte_count": byte_count,
                    "declared_hash": audit.sha256,
                    "shape": list(shape),
                    "layer": layer,
                }
            )
            ground_truth["shapes"][version][str(shard_index)] = list(shape)
            ground_truth["shards"][version][str(shard_index)] = {
                "byte_count": byte_count,
                "sha256": audit.sha256,
                "byte_sum": audit.byte_sum,
                "file": f"artifacts/{version}/shards/{shard_name}",
            }

        config = {
            "version": version,
            "declared_shard_count": shard_count,
            "layers": config_layers,
            "feature_map_ref": f"feature_maps/{version}.json",
        }
        write_json(version_dir / "config.json", config)

        manifest = {
            "version": version,
            "parent_version": parent,
            "config_ref": "config.json",
            "feature_map_ref": f"feature_maps/{version}.json",
            "shards": manifest_shards,
        }
        write_json(version_dir / "manifest.json", manifest)

        feature_rng = _seeded_rng(seed, version_index, 9001)
        feature_map = {
            "version": version,
            "features": [
                {
                    "name": f"mol_feat_{idx}",
                    "column": idx,
                    "dtype": "float32",
                    "salt": int(feature_rng.integers(0, 1_000_000)),
                }
                for idx in range(6)
            ],
        }
        write_json(root / "feature_maps" / f"{version}.json", feature_map)

    requests: list[dict] = []
    request_seq = 0
    for version_index, (version, _parent, _count, _ready) in enumerate(versions):
        for local_index in range(requests_per_version):
            rng = _seeded_rng(seed, 7000, version_index, local_index)
            request_seq += 1
            molecule_count = int(rng.integers(2, 6))
            request = {
                "request_id": f"REQ{request_seq:04d}",
                "molecule_batch_id": f"BATCH-{version}-{local_index:02d}",
                "declared_version": version,
                "molecule_count": molecule_count,
                "smiles_seed": int(rng.integers(0, 1_000_000_000)),
            }
            requests.append(request)
    write_json(root / "requests.json", {"requests": requests})
    ground_truth["requests"] = requests

    total_bytes = sum(
        shard_info["byte_count"]
        for version_info in ground_truth["shards"].values()
        for shard_info in version_info.values()
    )
    budget = {
        "node_id": "shared-inference-node-0",
        # 留出约 20% 余量，默认工作区可整体驻留；边界测试可覆盖预算声明。
        "budget_bytes": int(total_bytes * 1.2),
    }
    write_json(root / "budget.json", budget)

    readiness = {version: bool(ready) for version, _p, _c, ready in versions}
    write_json(root / "readiness.json", {"readiness": readiness})
    write_json(root / "ground_truth.json", ground_truth)
    return ground_truth
