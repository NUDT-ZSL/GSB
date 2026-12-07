"""需求 2：分片 -> 已提交对象的引用闭包，分片 -> 保留策略的保护关系。

- 对象清单中的 ``references`` 声明分片引用；``composed_of`` 支持对象组合，
  组合关系沿对象图传递，形成“对象 -> 分片”的引用闭包与反向“分片 -> 对象”
  保护来源（含直接/传递路径）。
- 策略规则按 selector（session_ids / session_prefix / station_ids /
  shard_ids / shard_prefix / all_sessions，维度间为 AND、维度内为 OR）
  匹配分片；仅 ``enabled != false`` 的规则生效。
- 一个分片被多个对象/策略保护时，来源全部列明，策略来源带规则版本。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .catalog import Catalog, ShardRecord, SessionCatalog
from .io_utils import sha256_json


@dataclass
class Protection:
    shard_sources: dict[str, list[dict[str, Any]]]
    object_direct_refs: dict[str, set[str]]
    object_closure_refs: dict[str, set[str]]
    object_paths: dict[tuple[str, str], list[str]]
    policy_matches: dict[str, set[str]]
    policy_rules_by_id: dict[str, dict[str, Any]]
    dangling_refs: list[dict[str, str]]
    rule_fingerprints: dict[str, str]

    @property
    def protected_shard_ids(self) -> set[str]:
        return {sid for sid, sources in self.shard_sources.items() if sources}

    def sources_of(self, shard_id: str) -> list[dict[str, Any]]:
        return self.shard_sources.get(shard_id, [])

    def is_protected(self, shard_id: str) -> bool:
        return bool(self.shard_sources.get(shard_id))

    def policy_version_for(self, policy_id: str) -> str | None:
        rule = self.policy_rules_by_id.get(policy_id)
        return str(rule["version"]) if rule else None

    def to_dict(self) -> dict[str, Any]:
        shard_source_view: dict[str, Any] = {}
        for shard_id in sorted(self.shard_sources):
            sources = self.shard_sources[shard_id]
            if not sources:
                continue
            shard_source_view[shard_id] = sources
        policy_view = {
            policy_id: sorted(shard_ids)
            for policy_id, shard_ids in sorted(self.policy_matches.items())
            if shard_ids
        }
        object_view = {
            object_id: sorted(refs)
            for object_id, refs in sorted(self.object_closure_refs.items())
            if refs
        }
        return {
            "schema": "heat-reclaim/protection-closure/v1",
            "protected_shard_count": len(self.protected_shard_ids),
            "protected_shard_ids": sorted(self.protected_shard_ids),
            "shard_protection_sources": shard_source_view,
            "object_reference_closure": object_view,
            "policy_protection": policy_view,
            "dangling_references": self.dangling_refs,
            "policy_versions": {
                pid: str(rule["version"])
                for pid, rule in sorted(self.policy_rules_by_id.items())
            },
        }


def normalize_ref(ref: Any) -> str | None:
    if isinstance(ref, str):
        return ref.strip() or None
    if isinstance(ref, dict):
        for key in ("shard_id", "shard", "id"):
            value = ref.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _selector_match(
    selector: dict[str, Any],
    *,
    session_id: str,
    station_id: str | None,
    shard_id: str | None,
) -> tuple[bool, list[str]]:
    """返回 (是否匹配, 命中的选择维度说明)。空 selector 视为全量匹配。"""
    if not selector:
        return True, ["empty_selector=all"]
    matched_via: list[str] = []

    if selector.get("all_sessions") is True:
        matched_via.append("all_sessions")

    if "session_ids" in selector:
        wanted = {str(x) for x in selector.get("session_ids") or []}
        if session_id in wanted:
            matched_via.append("session_ids")
        else:
            return False, []

    if selector.get("session_prefix"):
        prefix = str(selector["session_prefix"])
        if session_id.startswith(prefix):
            matched_via.append(f"session_prefix:{prefix}")
        else:
            return False, []

    if "station_ids" in selector:
        wanted = {str(x) for x in selector.get("station_ids") or []}
        if station_id is not None and station_id in wanted:
            matched_via.append("station_ids")
        else:
            return False, []

    if "shard_ids" in selector:
        wanted = {str(x) for x in selector.get("shard_ids") or []}
        if shard_id is not None and shard_id in wanted:
            matched_via.append("shard_ids")
        else:
            return False, []

    if selector.get("shard_prefix"):
        prefix = str(selector["shard_prefix"])
        if shard_id is not None and shard_id.startswith(prefix):
            matched_via.append(f"shard_prefix:{prefix}")
        else:
            return False, []

    # 若只给了 all_sessions=false 且无其它维度，按不匹配处理。
    if not matched_via and not selector:
        return True, ["empty_selector=all"]
    return bool(matched_via), matched_via


def selector_matches_session(
    selector: dict[str, Any], session: SessionCatalog
) -> tuple[bool, list[str]]:
    """会话级匹配（用于保留窗口取值）：忽略分片级维度。"""
    session_dims = {
        k: v
        for k, v in (selector or {}).items()
        if k in ("all_sessions", "session_ids", "session_prefix", "station_ids")
    }
    if not session_dims:
        return False, []
    return _selector_match(
        session_dims,
        session_id=session.session_id,
        station_id=session.station_id,
        shard_id=None,
    )


def _build_object_closure(
    objects: list[dict[str, Any]], known_shard_ids: set[str]
) -> tuple[
    dict[str, set[str]],
    dict[str, set[str]],
    dict[tuple[str, str], list[str]],
    list[dict[str, str]],
]:
    direct: dict[str, set[str]] = {}
    composition: dict[str, list[str]] = {}
    dangling: list[dict[str, str]] = []
    object_ids = {str(o["object_id"]) for o in objects}

    for obj in objects:
        oid = str(obj["object_id"])
        refs: set[str] = set()
        for raw_ref in obj.get("references", []) or []:
            shard_id = normalize_ref(raw_ref)
            if not shard_id:
                continue
            refs.add(shard_id)
            if shard_id not in known_shard_ids:
                dangling.append({"object_id": oid, "shard_id": shard_id, "kind": "missing_catalog_shard"})
        direct[oid] = refs
        composed = [str(x) for x in (obj.get("composed_of") or [])]
        composition[oid] = composed
        for child in composed:
            if child not in object_ids:
                dangling.append({"object_id": oid, "shard_id": child, "kind": "missing_composed_object"})

    # 计算每个对象可达的分片闭包与组合路径（带环保护）。
    closure_refs: dict[str, set[str]] = {}
    paths: dict[tuple[str, str], list[str]] = {}

    def dfs(oid: str, trail: tuple[str, ...]) -> set[str]:
        if oid in closure_refs:
            return closure_refs[oid]
        if oid in trail:  # 组合环：按已声明直接引用收口
            closure_refs[oid] = set(direct.get(oid, set()))
            return closure_refs[oid]
        reached: set[str] = set(direct.get(oid, set()))
        for child in composition.get(oid, []):
            child_refs = dfs(child, trail + (oid,))
            reached |= child_refs
            for shard_id in child_refs:
                key = (oid, shard_id)
                if key not in paths:
                    # 记录从 oid 到直接声明该分片的子对象链
                    paths[key] = [oid, child]
        closure_refs[oid] = reached
        return reached

    for oid in direct:
        dfs(oid, ())

    # 为“非直接”来源补全最短组合路径。
    for oid, refs in closure_refs.items():
        for shard_id in refs:
            if shard_id in direct.get(oid, set()):
                paths[(oid, shard_id)] = [oid]
            elif (oid, shard_id) not in paths:
                # BFS 找组合链
                queue: list[tuple[str, list[str]]] = [(oid, [oid])]
                seen = {oid}
                found: list[str] | None = None
                while queue:
                    current, chain = queue.pop(0)
                    if shard_id in direct.get(current, set()):
                        found = chain
                        break
                    for child in composition.get(current, []):
                        if child not in seen:
                            seen.add(child)
                            queue.append((child, chain + [child]))
                paths[(oid, shard_id)] = found or [oid]
    return direct, closure_refs, paths, dangling


def build_protection(
    catalog: Catalog,
    objects: list[dict[str, Any]],
    policies_doc: dict[str, Any],
) -> Protection:
    known_shard_ids = set(catalog.shards)
    direct, closure_refs, paths, dangling = _build_object_closure(objects, known_shard_ids)

    shard_sources: dict[str, list[dict[str, Any]]] = {
        sid: [] for sid in catalog.shards
    }

    # 对象引用闭包 -> 分片保护来源（含传递对象）。
    for oid in sorted(closure_refs):
        for shard_id in sorted(closure_refs[oid]):
            if shard_id not in shard_sources:
                continue  # 引用了目录外分片（dangling 已记录）
            chain = paths.get((oid, shard_id), [oid])
            is_direct = shard_id in direct.get(oid, set())
            source: dict[str, Any] = {
                "kind": "object",
                "source_id": oid,
                "relation": "direct" if is_direct else "transitive",
                "reference_path": chain,
                "version": None,
                "name": objects_by_id(objects).get(oid, {}).get("object_type", "telemetry"),
            }
            shard_sources[shard_id].append(source)

    rules = [r for r in (policies_doc.get("rules") or []) if isinstance(r, dict)]
    rules_by_id = {str(r["policy_id"]): r for r in rules if r.get("policy_id")}
    policy_matches: dict[str, set[str]] = {pid: set() for pid in rules_by_id}
    rule_fingerprints: dict[str, str] = {}

    for rule in rules:
        pid = str(rule["policy_id"])
        rule_fingerprints[pid] = sha256_json(
            {
                "version": rule.get("version"),
                "enabled": rule.get("enabled", True),
                "selector": rule.get("selector") or {},
                "retention_hours": rule.get("retention_hours"),
                "protect": rule.get("protect", True),
            }
        )
        if rule.get("enabled", True) is False:
            continue
        if rule.get("protect", True) is False:
            # 仅定义保留窗口、不产生删除保护的策略规则不进入保护关系。
            continue
        selector = rule.get("selector") or {}
        for shard_id, shard in catalog.shards.items():
            matched, via = _selector_match(
                selector,
                session_id=shard.session_id,
                station_id=shard.station_id,
                shard_id=shard_id,
            )
            if matched:
                policy_matches[pid].add(shard_id)
                shard_sources[shard_id].append(
                    {
                        "kind": "policy",
                        "source_id": pid,
                        "version": str(rule.get("version")),
                        "name": rule.get("name", pid),
                        "matched_via": via,
                        "retention_hours": rule.get("retention_hours"),
                    }
                )

    # 稳定排序：对象来源按 id，策略来源按 policy_id，保证逐分片可比。
    for shard_id in shard_sources:
        shard_sources[shard_id].sort(
            key=lambda s: (
                0 if s["kind"] == "object" else 1,
                s["source_id"],
                str(s.get("version") or ""),
            )
        )

    return Protection(
        shard_sources=shard_sources,
        object_direct_refs=direct,
        object_closure_refs=closure_refs,
        object_paths=paths,
        policy_matches=policy_matches,
        policy_rules_by_id=rules_by_id,
        dangling_refs=dangling,
        rule_fingerprints=rule_fingerprints,
    )


def objects_by_id(objects: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(o["object_id"]): o for o in objects if o.get("object_id")}


def source_key(source: dict[str, Any]) -> tuple[str, str, str | None]:
    """逐分片等价比较用的来源规范键。"""
    return (source["kind"], source["source_id"], source.get("version"))
