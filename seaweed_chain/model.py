"""Scenario JSON model, loading, deterministic fingerprint and validation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import E_SNAPSHOT_INCONSISTENT, BusinessError

FORMAT_NAME = "seaweed-telemetry-snapshot-chain/v1"


def canonical_fingerprint(scenario: dict[str, Any]) -> str:
    """Hash writes + snapshot events; used to detect chain version changes."""
    payload = {
        "writes": scenario.get("writes"),
        "snapshot_events": scenario.get("snapshot_events"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def write_json(path: str | Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def load_scenario(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        scenario = json.load(handle)
    validate_scenario(scenario, source=str(path))
    return scenario


def _inconsistent(location: str, message: str, **details: Any) -> None:
    raise BusinessError(
        E_SNAPSHOT_INCONSISTENT,
        f"快照链一致性校验失败：{message}",
        {"location": location, **details},
    )


def validate_scenario(scenario: Any, source: str = "<dict>") -> bool:
    """Validate contiguous write seqs and strictly monotonic snapshot versions.

    Every conflict raises BusinessError(E_SNAPSHOT_INCONSISTENT) with the
    concrete JSON location and expected/actual values in ``details``.
    """
    if not isinstance(scenario, dict):
        _inconsistent("$", "场景根节点必须是 JSON 对象", source=source)

    writes = scenario.get("writes")
    events = scenario.get("snapshot_events")
    if not isinstance(writes, list) or not writes:
        _inconsistent("writes", "写入序列缺失或为空列表", source=source)
    if not isinstance(events, list) or not events:
        _inconsistent("snapshot_events", "快照事件序列缺失或为空列表", source=source)

    write_count = len(writes)
    expected_seq = 1
    for index, write in enumerate(writes):
        location = f"writes[{index}]"
        if not isinstance(write, dict):
            _inconsistent(location, "写入记录必须是对象")
        seq = write.get("seq")
        key = write.get("key")
        value = write.get("value")
        if not isinstance(seq, int) or isinstance(seq, bool):
            _inconsistent(f"{location}.seq", "写入序号必须是整数", actual=seq)
        if seq != expected_seq:
            _inconsistent(
                f"{location}.seq",
                f"写入序号断裂：期望序号 {expected_seq}，实际 {seq}",
                expected=expected_seq,
                actual=seq,
                index=index,
            )
        if not isinstance(key, str) or not key:
            _inconsistent(f"{location}.key", "传感器键必须是非空字符串", actual=key)
        if not isinstance(value, int) or isinstance(value, bool):
            _inconsistent(f"{location}.value", "遥测读数必须是整数", actual=value)
        expected_seq = seq + 1

    previous_time = 0
    previous_create_version: int | None = None
    create_version_set: set[int] = set()
    deleted_targets: set[int] = set()
    create_time_by_version: dict[int, int] = {}

    for index, event in enumerate(events):
        location = f"snapshot_events[{index}]"
        if not isinstance(event, dict):
            _inconsistent(location, "快照事件必须是对象")
        kind = event.get("kind") or event.get("type")
        version = event.get("version")
        moment = event.get("time")
        if kind not in ("create", "delete"):
            _inconsistent(f"{location}.kind", f"未知事件类型 {kind!r}，仅支持 create/delete")
        if not isinstance(version, int) or isinstance(version, bool):
            _inconsistent(f"{location}.version", "快照版本号必须是整数", actual=version)
        if not isinstance(moment, int) or isinstance(moment, bool):
            _inconsistent(f"{location}.time", "逻辑时刻必须是整数", actual=moment)
        if moment < 1 or moment > write_count:
            _inconsistent(
                f"{location}.time",
                f"逻辑时刻 {moment} 超出写入序号范围 [1, {write_count}]",
                write_count=write_count,
            )
        if moment <= previous_time:
            _inconsistent(
                f"{location}.time",
                f"事件逻辑时刻未严格递增：前一事件时刻 {previous_time}，当前 {moment}",
                previous_time=previous_time,
                actual_time=moment,
            )
        previous_time = moment

        if kind == "create":
            if version in create_version_set:
                _inconsistent(
                    f"{location}.version",
                    f"快照版本号重复：{version}",
                    version=version,
                )
            if previous_create_version is not None and version <= previous_create_version:
                _inconsistent(
                    f"{location}.version",
                    "快照版本号非单调递增："
                    f"上一创建版本 {previous_create_version}，当前版本 {version}",
                    previous_version=previous_create_version,
                    actual_version=version,
                )
            create_version_set.add(version)
            create_time_by_version[version] = moment
            previous_create_version = version
        else:
            if version not in create_version_set:
                _inconsistent(
                    f"{location}.version",
                    f"删除事件引用了不存在的快照版本 {version}",
                    target_version=version,
                )
            if version in deleted_targets:
                _inconsistent(
                    f"{location}.version",
                    f"快照版本 {version} 被重复删除",
                    target_version=version,
                )
            if moment <= create_time_by_version[version]:
                _inconsistent(
                    f"{location}.time",
                    f"删除时刻 {moment} 不晚于快照 {version} 的创建时刻 "
                    f"{create_time_by_version[version]}",
                    target_version=version,
                    create_time=create_time_by_version[version],
                    delete_time=moment,
                )
            deleted_targets.add(version)

    if not create_version_set:
        _inconsistent("snapshot_events", "序列中没有任何 create 快照事件")
    return True
