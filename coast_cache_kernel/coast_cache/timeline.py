"""请求流与模型版本事件的解析、时间线合并与缓存键索引。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .spec import REGION_CODES, cache_key, key_hash


def load_jsonl(path: str) -> list[dict]:
    from .spec import read_jsonl

    return read_jsonl(path)


def load_dataset(data_dir: str) -> dict:
    """读取生成器产出的全部输入文件。"""
    import json
    import os

    def load_json(name: str) -> dict:
        with open(os.path.join(data_dir, name), "r", encoding="utf-8") as handle:
            return json.load(handle)

    return {
        "config": load_json("cache_config.json"),
        "regions": load_json("regions.json"),
        "terminals": load_json("terminals.json"),
        "version_events": load_json("version_events.json"),
        "truth": load_json("truth_levels.json"),
        "summary": load_json("generation_summary.json"),
        "requests": load_jsonl(os.path.join(data_dir, "requests.jsonl")),
    }


def sorted_events(events: list[dict]) -> list[dict]:
    return sorted(events, key=lambda event: (float(event["timestamp"]), event["event_id"]))


def active_version_at(events: list[dict], region_code: str, timestamp: float) -> str:
    """按事件序列重放，返回某区域在给定时刻生效的模型版本。"""
    active: str | None = None
    for event in sorted_events(events):
        if float(event["timestamp"]) > float(timestamp):
            break
        scope = event.get("scope", "REGION")
        if event["event_type"] == "MODEL_VERSION_BASELINE" or scope == "ALL_REGIONS" or event.get("region_code") == "ALL":
            active = event["to_version"]
        elif event.get("region_code") == region_code:
            active = event["to_version"]
    if active is None:
        raise ValueError(f"区域 {region_code} 在 t={timestamp} 前没有任何版本基线事件")
    return active


def final_active_versions(events: list[dict]) -> dict[str, str]:
    """事件序列全部应用后各区域的当前模型版本。"""
    return {region: active_version_at(events, region, float("inf")) for region in REGION_CODES}


@dataclass
class KeyFirstSeen:
    cache_key: str
    key_hash: str
    region_code: str
    model_version: str
    first_request_id: str
    first_terminal_id: str
    first_seen_at: float
    first_seen_iso: str
    request_count: int = 0


def build_key_index(requests: list[dict], events: list[dict]) -> dict[str, KeyFirstSeen]:
    """解析请求流，构造 (区域, 模型版本) -> 缓存键 的稳定索引。

    按请求时刻（请求 ID 与生成顺序一致）扫描，记录每条键首次出现时
    由哪个终端在哪个请求时刻触发。
    """
    ordered = sorted(requests, key=lambda req: (float(req["timestamp"]), req["request_id"]))
    index: dict[str, KeyFirstSeen] = {}
    for request in ordered:
        region = request["region_code"]
        version = active_version_at(events, region, float(request["timestamp"]))
        key = cache_key(region, version)
        if key not in index:
            index[key] = KeyFirstSeen(
                cache_key=key,
                key_hash=key_hash(key),
                region_code=region,
                model_version=version,
                first_request_id=request["request_id"],
                first_terminal_id=request["terminal_id"],
                first_seen_at=float(request["timestamp"]),
                first_seen_iso=request["time_iso"],
            )
        index[key].request_count += 1
    return index


def key_integrity_check(index: dict[str, KeyFirstSeen]) -> dict:
    """校验键稳定性与版本区分性。"""
    by_region_version: dict[tuple[str, str], set[str]] = {}
    by_region_versions: dict[str, set[str]] = {}
    for info in index.values():
        by_region_version.setdefault((info.region_code, info.model_version), set()).add(info.cache_key)
        by_region_versions.setdefault(info.region_code, set()).add(info.model_version)

    stable = all(len(keys) == 1 for keys in by_region_version.values())
    version_distinct = True
    for region, versions in by_region_versions.items():
        keys = {cache_key(region, version) for version in versions}
        if len(keys) != len(versions):
            version_distinct = False

    # 直接验证同一 (区域,版本) 两次构造完全一致、不同版本键不同。
    probe_ok = True
    for region in REGION_CODES:
        versions = sorted(by_region_versions.get(region, set()))
        if len(versions) >= 2:
            constructed = [cache_key(region, version) for version in versions]
            if len(set(constructed)) != len(constructed):
                probe_ok = False
        if cache_key(region, versions[0]) != cache_key(region, versions[0]):
            probe_ok = False

    return {
        "stable_same_region_version_key": bool(stable and probe_ok),
        "different_versions_different_keys": bool(version_distinct),
        "distinct_key_count": len(index),
        "region_version_pair_count": len(by_region_version),
    }
