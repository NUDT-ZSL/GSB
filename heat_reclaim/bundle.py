"""输入目录装载：会话记录、对象清单、保留策略、容量配置与可选推送记录。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import INPUT_FILES
from .io_utils import InputError, read_json, sha256_file


@dataclass
class InputBundle:
    input_dir: Path
    sessions_doc: dict[str, Any]
    objects_doc: dict[str, Any]
    policies_doc: dict[str, Any]
    capacity_doc: dict[str, Any]
    push_doc: dict[str, Any] | None = None
    fingerprints: dict[str, str] = field(default_factory=dict)

    @property
    def reports(self) -> list[dict[str, Any]]:
        return extract_reports(self.sessions_doc)

    @property
    def objects(self) -> list[dict[str, Any]]:
        return list(self.objects_doc.get("objects", []) or [])

    @property
    def rules(self) -> list[dict[str, Any]]:
        return list(self.policies_doc.get("rules", []) or [])

    @property
    def pushes(self) -> list[dict[str, Any]]:
        if not self.push_doc:
            return []
        return list(self.push_doc.get("pushes", []) or [])


def extract_reports(sessions_doc: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容两种会话记录形态：

    1. 扁平上报行 ``{"reports": [{session_id, shard_index, bytes, logical_time,...}]}``；
    2. 嵌套会话 ``{"sessions": [{session_id, station_id, shards: [{shard_index,...}]}]}``。
    """
    if not isinstance(sessions_doc, dict):
        raise InputError("sessions.json 顶层必须是对象")
    reports: list[dict[str, Any]] = []
    flat = sessions_doc.get("reports")
    if isinstance(flat, list):
        reports.extend(dict(row) for row in flat if isinstance(row, dict))
    for session in sessions_doc.get("sessions", []) or []:
        if not isinstance(session, dict):
            continue
        session_id = session.get("session_id")
        station_id = session.get("station_id")
        for shard in session.get("shards", []) or []:
            if not isinstance(shard, dict):
                continue
            row = dict(shard)
            row.setdefault("session_id", session_id)
            row.setdefault("station_id", station_id)
            reports.append(row)
    if not reports:
        raise InputError("会话记录中没有任何分片上报行（reports/sessions 均为空）")
    return reports


def load_input_bundle(input_dir: Path | str, *, require_push: bool = False) -> InputBundle:
    input_dir = Path(input_dir)
    if not input_dir.is_dir():
        raise InputError(f"输入目录不存在: {input_dir}")

    paths = {key: input_dir / filename for key, filename in INPUT_FILES.items()}
    required = ["sessions", "objects", "policies", "capacity"]
    for key in required:
        if not paths[key].is_file():
            raise InputError(f"缺少必需输入文件 {paths[key].name}（目录 {input_dir}）")

    sessions_doc = read_json(paths["sessions"])
    objects_doc = read_json(paths["objects"])
    policies_doc = read_json(paths["policies"])
    capacity_doc = read_json(paths["capacity"])
    push_path = paths["push_records"]
    push_doc = read_json(push_path) if push_path.is_file() else None
    if require_push and push_doc is None:
        raise InputError(f"缺少推送记录文件 {push_path.name}")

    fingerprints: dict[str, str] = {}
    for key, path in paths.items():
        if path.is_file():
            fingerprints[key] = sha256_file(path)

    bundle = InputBundle(
        input_dir=input_dir.resolve(),
        sessions_doc=sessions_doc,
        objects_doc=objects_doc,
        policies_doc=policies_doc,
        capacity_doc=capacity_doc,
        push_doc=push_doc,
        fingerprints=fingerprints,
    )
    validate_bundle(bundle)
    return bundle


def validate_bundle(bundle: InputBundle) -> None:
    cap = bundle.capacity_doc
    if not isinstance(cap.get("capacity_bytes"), int) or cap["capacity_bytes"] < 0:
        raise InputError("capacity.json 需要非负整数 capacity_bytes")
    if not cap.get("as_of"):
        raise InputError("capacity.json 需要 as_of 逻辑时刻（容量告警评估时刻）")
    if "default_retention_hours" in cap and not isinstance(
        cap["default_retention_hours"], (int, float)
    ):
        raise InputError("capacity.json 的 default_retention_hours 必须是数值")
    for index, rule in enumerate(bundle.rules):
        if not rule.get("policy_id"):
            raise InputError(f"policies.json 第 {index + 1} 条规则缺少 policy_id")
        if not rule.get("version"):
            raise InputError(f"策略 {rule.get('policy_id')} 缺少 version 版本标识")
    for index, obj in enumerate(bundle.objects):
        if not obj.get("object_id"):
            raise InputError(f"objects.json 第 {index + 1} 个对象缺少 object_id")
        refs = obj.get("references", [])
        if not isinstance(refs, list):
            raise InputError(f"对象 {obj.get('object_id')} 的 references 必须是列表")
