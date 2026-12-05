"""制品清单解析、元数据校验与逐分片完整性核对。

设计约束：

- 任一版本异常都被捕获为 :class:`Issue`，绝不中断其余版本解析；
- 解析期错误稳定归入 ``E_META``（元数据自身非法）或 ``E_REF``
  （父版本、特征映射、分片文件等引用无法解析）；
- 逐分片审计产出声明值与实测值，受影响版本一律判定为不可加载。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .hashing import audit_file
from .jsonio import read_json
from .models import (
    E_META,
    E_REF,
    FILE_MISSING,
    HASH_MISMATCH,
    SHAPE_MISMATCH,
    SIZE_MISMATCH,
    CorruptShard,
    Issue,
)


@dataclass
class ParsedVersion:
    """通过解析阶段的版本及其清单/配置对象。"""

    version: str
    manifest: dict
    config: dict
    directory: Path


def load_budget(workspace: str | Path) -> dict:
    return read_json(Path(workspace) / "budget.json")


def load_readiness(workspace: str | Path) -> dict[str, bool]:
    path = Path(workspace) / "readiness.json"
    if not path.exists():
        return {}
    return dict(read_json(path).get("readiness", {}))


def load_requests(workspace: str | Path) -> list[dict]:
    return list(read_json(Path(workspace) / "requests.json").get("requests", []))


def _index_manifests(workspace: Path) -> tuple[dict[str, dict], list[Issue]]:
    issues: list[Issue] = []
    manifests: dict[str, dict] = {}
    for manifest_path in sorted((workspace / "artifacts").glob("*/manifest.json")):
        try:
            manifest = read_json(manifest_path)
        except Exception as exc:  # 损坏的 JSON 不能影响其他版本
            issues.append(
                Issue(
                    version=manifest_path.parent.name,
                    code=E_META,
                    message=f"manifest 无法解析: {exc}",
                )
            )
            continue
        version = manifest.get("version")
        if not isinstance(version, str) or not version:
            issues.append(
                Issue(
                    version=manifest_path.parent.name,
                    code=E_META,
                    message="manifest 缺少合法 version 字段",
                )
            )
            continue
        if version in manifests:
            issues.append(
                Issue(version=version, code=E_META, message="版本号重复")
            )
            continue
        manifests[version] = manifest
    return manifests, issues


def _positive_dimension_sum(shape) -> bool:
    return (
        isinstance(shape, list)
        and len(shape) > 0
        and all(isinstance(dim, int) and dim > 0 for dim in shape)
        and sum(shape) > 0
    )


def _parse_one(
    version: str,
    manifest: dict,
    workspace: Path,
    known_versions: set[str],
) -> tuple[ParsedVersion | None, list[Issue]]:
    issues: list[Issue] = []
    version_dir = workspace / "artifacts" / version

    config_ref = manifest.get("config_ref", "config.json")
    config_path = version_dir / config_ref
    if not config_path.exists():
        issues.append(Issue(version, E_REF, f"配置文件缺失: {config_ref}"))
        return None, issues
    try:
        config = read_json(config_path)
    except Exception as exc:
        issues.append(Issue(version, E_META, f"配置文件无法解析: {exc}"))
        return None, issues

    shards = manifest.get("shards")
    if not isinstance(shards, list) or not shards:
        issues.append(Issue(version, E_META, "分片列表为空或类型非法"))
        return None, issues

    expected_indices = list(range(len(shards)))
    actual_indices = [shard.get("shard_index") for shard in shards]
    if actual_indices != expected_indices:
        issues.append(
            Issue(
                version,
                E_META,
                f"分片编号必须从 0 连续，实测 {actual_indices}",
            )
        )

    for shard in shards:
        if not _positive_dimension_sum(shard.get("shape")):
            issues.append(
                Issue(
                    version,
                    E_META,
                    f"分片 {shard.get('shard_index')} 形状维度和必须为正整数",
                )
            )

    declared_count = config.get("declared_shard_count")
    if declared_count != len(shards):
        issues.append(
            Issue(
                version,
                E_META,
                f"配置声明分片数 {declared_count} 与实际 {len(shards)} 不一致",
            )
        )

    parent = manifest.get("parent_version")
    if parent is not None and parent not in known_versions:
        issues.append(
            Issue(
                version,
                E_REF,
                f"谱系父版本无法解析: {parent}",
            )
        )

    feature_ref = manifest.get("feature_map_ref")
    if not feature_ref or not (workspace / feature_ref).exists():
        issues.append(
            Issue(
                version,
                E_REF,
                f"特征映射表引用无法解析: {feature_ref}",
            )
        )

    if issues:
        return None, issues
    return ParsedVersion(version, manifest, config, version_dir), issues


def _audit_shards(parsed: ParsedVersion) -> tuple[list[CorruptShard], list[dict]]:
    corrupt: list[CorruptShard] = []
    audits: list[dict] = []
    config_layers = {
        layer["layer"]: layer["shape"] for layer in parsed.config.get("layers", [])
    }

    for shard in parsed.manifest["shards"]:
        index = shard["shard_index"]
        shard_path = parsed.directory / shard["file"]
        if not shard_path.exists():
            corrupt.append(
                CorruptShard(parsed.version, index, FILE_MISSING, shard["file"], None)
            )
            continue

        audit = audit_file(shard_path)
        audits.append(
            {
                "version": parsed.version,
                "shard_index": index,
                "file": shard["file"],
                "declared_hash": shard["declared_hash"],
                "observed_hash": audit.sha256,
                "declared_byte_count": shard["byte_count"],
                "observed_byte_count": audit.byte_count,
                "block_count": audit.block_count,
                "byte_sum": audit.byte_sum,
            }
        )

        if audit.byte_count != shard["byte_count"]:
            corrupt.append(
                CorruptShard(
                    parsed.version,
                    index,
                    SIZE_MISMATCH,
                    shard["byte_count"],
                    audit.byte_count,
                )
            )
        if audit.sha256 != shard["declared_hash"]:
            corrupt.append(
                CorruptShard(
                    parsed.version,
                    index,
                    HASH_MISMATCH,
                    shard["declared_hash"],
                    audit.sha256,
                )
            )

        layer = shard.get("layer")
        configured_shape = config_layers.get(layer)
        if configured_shape != shard.get("shape"):
            corrupt.append(
                CorruptShard(
                    parsed.version,
                    index,
                    SHAPE_MISMATCH,
                    {"layer": layer, "config_shape": configured_shape},
                    {"layer": layer, "shard_shape": shard.get("shape")},
                )
            )

    return corrupt, audits


def validate_workspace(workspace: str | Path) -> dict:
    """执行完整解析与逐分片审计，返回可直接持久化的报告字典。"""

    workspace = Path(workspace)
    manifests, issues = _index_manifests(workspace)
    known_versions = set(manifests)
    parsed_versions: dict[str, ParsedVersion] = {}

    for version, manifest in sorted(manifests.items()):
        try:
            parsed, parse_issues = _parse_one(
                version, manifest, workspace, known_versions
            )
        except Exception as exc:  # 兜底：异常版本不得中断整体解析
            parse_issues = [Issue(version, E_META, f"未预期解析异常: {exc}")]
            parsed = None
        issues.extend(parse_issues)
        if parsed is not None:
            parsed_versions[version] = parsed

    corrupt_shards: list[CorruptShard] = []
    shard_audits: list[dict] = []
    for version, parsed in sorted(parsed_versions.items()):
        corrupt, audits = _audit_shards(parsed)
        corrupt_shards.extend(corrupt)
        shard_audits.extend(audits)

    integrity_rejected = {item.version for item in corrupt_shards}
    parse_rejected = {item.version for item in issues}
    loadable = sorted(
        version
        for version in parsed_versions
        if version not in integrity_rejected and version not in parse_rejected
    )

    version_sizes: dict[str, int] = {}
    for version, parsed in parsed_versions.items():
        version_sizes[version] = sum(
            shard["byte_count"] for shard in parsed.manifest["shards"]
        )

    return {
        "loadable_versions": loadable,
        "rejected": [issue.to_dict() for issue in issues],
        "corrupt_shards": [item.to_dict() for item in corrupt_shards],
        "shard_audits": shard_audits,
        "unloadable_versions": sorted(parse_rejected | integrity_rejected),
        "version_sizes_bytes": dict(sorted(version_sizes.items())),
        "lineage": {
            version: parsed.manifest.get("parent_version")
            for version, parsed in sorted(parsed_versions.items())
        },
        "readiness": load_readiness(workspace),
    }
