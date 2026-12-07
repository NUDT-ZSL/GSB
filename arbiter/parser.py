"""离线批次清单与合并规则配置解析。

所有输入文件均为 UTF-8 JSON。解析阶段逐条确认批次标识、制品名称与
版本声明存在且可解析；无法解析的清单记入 ``parse_errors`` 并剔除，
不参与后续任何裁决。
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Tuple

from .model import ArtifactDecl, BatchManifest, DependencyDecl, DuplicateUpload
from .versioning import Version, VersionError, VersionRange


class InputError(ValueError):
    """输入目录或规则配置结构性错误。"""


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _require(mapping: dict, key: str, batch_id: str, kind: str) -> object:
    if key not in mapping:
        raise ValueError(f"{kind} {batch_id} 缺少字段 {key!r}")
    return mapping[key]


def parse_manifest(path: str) -> BatchManifest:
    """解析单个批次清单文件，字段缺失或版本不可解析时抛出 ``ValueError``。"""
    data = _read_json(path)
    batch_id = data.get("batch_id")
    if not isinstance(batch_id, str) or not batch_id:
        raise ValueError(f"文件 {path} 的 batch_id 缺失或不可解析")
    terminal_id = _require(data, "terminal_id", batch_id, "批次")
    if not isinstance(terminal_id, str) or not terminal_id:
        raise ValueError(f"批次 {batch_id} 的 terminal_id 缺失或不可解析")
    priority = _require(data, "terminal_priority", batch_id, "批次")
    if not isinstance(priority, int) or isinstance(priority, bool) or priority < 0:
        raise ValueError(f"批次 {batch_id} 的 terminal_priority 必须是非负整数")
    upload_seq = _require(data, "upload_seq", batch_id, "批次")
    if not isinstance(upload_seq, int) or isinstance(upload_seq, bool) or upload_seq < 0:
        raise ValueError(f"批次 {batch_id} 的 upload_seq 必须是非负整数")

    raw_produces = data.get("produces", [])
    if not isinstance(raw_produces, list):
        raise ValueError(f"批次 {batch_id} 的 produces 必须是列表")
    produces: List[ArtifactDecl] = []
    produced_names: Dict[str, str] = {}
    for index, item in enumerate(raw_produces):
        if not isinstance(item, dict):
            raise ValueError(f"批次 {batch_id} 的 produces[{index}] 必须是对象")
        name = item.get("name")
        category = item.get("category")
        if not isinstance(name, str) or not name:
            raise ValueError(f"批次 {batch_id} 的 produces[{index}].name 缺失或不可解析")
        if not isinstance(category, str) or not category:
            raise ValueError(f"批次 {batch_id} 的 produces[{index}].category 缺失或不可解析")
        if name in produced_names:
            raise ValueError(
                f"批次 {batch_id} 内制品 {name} 被重复声明（{produced_names[name]} 与 {category}）"
            )
        produced_names[name] = category
        version = Version.parse(item.get("version"))
        payload = item.get("payload", f"{name}@{version}")
        checksum = item.get("checksum", f"sha256:{batch_id}:{name}:{version}")
        if not isinstance(payload, str) or not isinstance(checksum, str):
            raise ValueError(f"批次 {batch_id} 的制品 {name} 的 payload/checksum 必须是字符串")
        produces.append(
            ArtifactDecl(
                name=name,
                category=category,
                version=version,
                payload=payload,
                checksum=checksum,
            )
        )

    raw_depends = data.get("depends_on", [])
    if not isinstance(raw_depends, list):
        raise ValueError(f"批次 {batch_id} 的 depends_on 必须是列表")
    depends: List[DependencyDecl] = []
    dependency_names: Dict[str, None] = {}
    for index, item in enumerate(raw_depends):
        if not isinstance(item, dict):
            raise ValueError(f"批次 {batch_id} 的 depends_on[{index}] 必须是对象")
        artifact = item.get("artifact")
        if not isinstance(artifact, str) or not artifact:
            raise ValueError(f"批次 {batch_id} 的 depends_on[{index}].artifact 缺失或不可解析")
        if artifact in dependency_names:
            raise ValueError(f"批次 {batch_id} 对制品 {artifact} 存在重复依赖声明")
        dependency_names[artifact] = None
        version_range = VersionRange.parse(item.get("version_range"))
        depends.append(DependencyDecl(artifact=artifact, version_range=version_range))

    return BatchManifest(
        batch_id=batch_id,
        terminal_id=terminal_id,
        terminal_priority=priority,
        upload_seq=upload_seq,
        produces=tuple(produces),
        depends_on=tuple(depends),
        source_file=os.path.basename(path),
    )


def load_manifests(input_dir: str) -> Tuple[Dict[str, BatchManifest], List[DuplicateUpload], List[str]]:
    """读取目录下全部 ``*.json`` 清单并按 ``upload_seq`` 去重。

    同一 ``batch_id`` 重复上传时保留 ``upload_seq`` 最大的一份，
    旧版本上传登记为 :class:`DuplicateUpload`，不进入依赖图。
    """
    if not os.path.isdir(input_dir):
        raise InputError(f"批次输入目录不存在：{input_dir}")
    files = sorted(
        os.path.join(input_dir, name)
        for name in os.listdir(input_dir)
        if name.endswith(".json")
    )
    if not files:
        raise InputError(f"批次输入目录 {input_dir} 下没有 JSON 清单")

    parsed: List[BatchManifest] = []
    parse_errors: List[str] = []
    for path in files:
        try:
            parsed.append(parse_manifest(path))
        except (ValueError, VersionError, json.JSONDecodeError) as exc:
            parse_errors.append(f"{os.path.basename(path)}: {exc}")

    latest: Dict[str, BatchManifest] = {}
    duplicates: List[DuplicateUpload] = []
    for manifest in sorted(parsed, key=lambda item: (item.batch_id, item.upload_seq, item.source_file)):
        previous = latest.get(manifest.batch_id)
        if previous is None:
            latest[manifest.batch_id] = manifest
            continue
        if manifest.upload_seq >= previous.upload_seq:
            kept, discarded = manifest, previous
        else:
            kept, discarded = previous, manifest
        latest[manifest.batch_id] = kept
        duplicates.append(
            DuplicateUpload(
                batch_id=manifest.batch_id,
                kept_file=kept.source_file,
                discarded_file=discarded.source_file,
                kept_seq=kept.upload_seq,
                discarded_seq=discarded.upload_seq,
            )
        )
    duplicates.sort(key=lambda item: (item.batch_id, item.discarded_seq))
    return latest, duplicates, parse_errors


def load_rules(rules_dir: str) -> dict:
    """读取合并规则配置（评分权重与逐类别提升规则）。"""
    if not os.path.isdir(rules_dir):
        raise InputError(f"规则目录不存在：{rules_dir}")
    path = os.path.join(rules_dir, "merge_rules.json")
    if not os.path.exists(path):
        raise InputError(f"规则文件缺失：{path}")
    data = _read_json(path)

    weights = data.get("score_weights", {})
    for key in ("ready_time", "terminal_priority", "waited_rounds"):
        value = weights.get(key, 0)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise InputError(f"score_weights.{key} 必须是非负数值")
    promotion_rules = data.get("promotion_rules", [])
    if not isinstance(promotion_rules, list) or not promotion_rules:
        raise InputError("promotion_rules 必须是非空列表")
    seen_categories: Dict[str, None] = {}
    for rule in promotion_rules:
        for key in ("rule_id", "category", "min_version"):
            if not isinstance(rule.get(key), str) or not rule[key]:
                raise InputError(f"提升规则缺少有效字段 {key!r}: {rule!r}")
        # 仅校验 min_version 可解析
        Version.parse(rule["min_version"])
        if rule["category"] in seen_categories:
            raise InputError(f"类别 {rule['category']} 存在多条提升规则")
        seen_categories[rule["category"]] = None
    return data
