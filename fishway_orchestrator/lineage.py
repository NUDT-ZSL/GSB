from __future__ import annotations

from typing import Any, Dict, List, Optional


REJECT_DUPLICATE_VERSION = "DUPLICATE_VERSION"
REJECT_PARENT_UNRESOLVABLE = "PARENT_UNRESOLVABLE"
REJECT_TIME_REGRESSION = "LOGICAL_TIME_REGRESSION"
REJECT_INVALID_RECORD = "INVALID_VERSION_RECORD"
REJECT_PARENT_CYCLE = "PARENT_CYCLE"
REJECT_WITHDRAW_TARGET = "WITHDRAW_TARGET_UNRESOLVABLE"


def _now(sample: Dict[str, Any]) -> int:
    policy = sample.get("policy") or {}
    return int(sample.get("evaluation_logical_time", policy.get("evaluation_logical_time", 180)))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def build_lineage(sample: Dict[str, Any], now: Optional[int] = None) -> Dict[str, Any]:
    cutoff = int(now if now is not None else _now(sample))
    configs = sample.get("configs", [])
    config_meta: Dict[str, Dict[str, Any]] = {
        str(item["config_id"]): item for item in configs if item.get("config_id")
    }
    for event in sample.get("version_events", []):
        config_id = event.get("config_id")
        if config_id and str(config_id) not in config_meta:
            config_meta[str(config_id)] = {
                "config_id": str(config_id),
                "section_id": str(event.get("section_id", "")),
                "key": str(event.get("key", "")),
                "display_name": str(event.get("config_id")),
            }
    for event in sample.get("withdrawal_events", []):
        config_id = event.get("config_id")
        if config_id and str(config_id) not in config_meta:
            config_meta[str(config_id)] = {
                "config_id": str(config_id),
                "section_id": str(event.get("section_id", "")),
                "key": str(event.get("key", "")),
                "display_name": str(event.get("config_id")),
            }

    all_rejections: List[Dict[str, Any]] = []
    lineages: Dict[str, Dict[str, Any]] = {}

    for config_id in sorted(config_meta):
        meta = config_meta[config_id]
        local_rejections: List[Dict[str, Any]] = []
        raw_events = [
            event for event in sample.get("version_events", [])
            if str(event.get("config_id")) == config_id
        ]
        raw_events.sort(key=lambda event: int(event.get("raw_index", 0)) if _is_int(event.get("raw_index")) else 0)

        duplicate_groups: Dict[int, List[Dict[str, Any]]] = {}
        for raw_index, event in enumerate(raw_events):
            event = dict(event)
            event["_raw_index"] = raw_index
            version = event.get("version")
            if _is_int(version):
                duplicate_groups.setdefault(int(version), []).append(event)

        duplicate_rejected: set[str] = set()
        for version, group in duplicate_groups.items():
            if len(group) <= 1:
                continue
            canonical = min(
                group,
                key=lambda item: (str(item.get("event_id") or ""), int(item["_raw_index"])),
            )
            for event in group:
                if event.get("event_id") == canonical.get("event_id"):
                    continue
                code = REJECT_DUPLICATE_VERSION
                rejection = {
                    "code": code,
                    "config_id": config_id,
                    "event_id": event.get("event_id"),
                    "version": version,
                    "logical_time": event.get("logical_time"),
                    "raw_index": event["_raw_index"],
                    "reason": f"配置项 {config_id} 的版本号 {version} 重复；保留规范记录 {canonical.get('event_id')}，本条拒绝入谱",
                }
                all_rejections.append(rejection)
                local_rejections.append(rejection)
                duplicate_rejected.add(str(event.get("event_id")))

        candidates: List[Dict[str, Any]] = []
        for event in raw_events:
            if str(event.get("event_id")) in duplicate_rejected:
                continue
            candidate = dict(event)
            candidate["_raw_index"] = raw_events.index(event)
            candidates.append(candidate)

        entries_by_version: Dict[int, Dict[str, Any]] = {}
        schema_rejections: List[Dict[str, Any]] = []
        for event in candidates:
            event_id = event.get("event_id")
            version = event.get("version")
            logical_time = event.get("logical_time")
            if not event_id or not _is_int(version) or not _is_int(logical_time):
                schema_rejections.append({
                    "code": REJECT_INVALID_RECORD,
                    "config_id": config_id,
                    "event_id": event_id,
                    "version": version,
                    "logical_time": logical_time,
                    "raw_index": event.get("_raw_index"),
                    "reason": "版本记录缺少 event_id、整数 version 或整数 logical_time",
                })
                continue
            if logical_time < 0:
                schema_rejections.append({
                    "code": REJECT_INVALID_RECORD,
                    "config_id": config_id,
                    "event_id": event_id,
                    "version": version,
                    "logical_time": logical_time,
                    "raw_index": event.get("_raw_index"),
                    "reason": "提交逻辑时刻不能为负数",
                })
                continue
            entries_by_version[int(version)] = event

        all_rejections.extend(schema_rejections)
        local_rejections.extend(schema_rejections)
        status_by_event: Dict[str, str] = {}
        accepted_nodes: Dict[int, Dict[str, Any]] = {}

        def reject(event: Dict[str, Any], code: str, reason: str) -> None:
            rejection = {
                "code": code,
                "config_id": config_id,
                "event_id": event.get("event_id"),
                "version": event.get("version"),
                "logical_time": event.get("logical_time"),
                "raw_index": event.get("_raw_index"),
                "reason": reason,
            }
            all_rejections.append(rejection)
            local_rejections.append(rejection)
            status_by_event[str(event.get("event_id"))] = "rejected"

        def validate(event: Dict[str, Any], stack: set[str]) -> str:
            event_id = str(event.get("event_id"))
            if event_id in status_by_event:
                return status_by_event[event_id]
            if event_id in stack:
                reject(event, REJECT_PARENT_CYCLE, f"版本沿用链在 {event_id} 处出现循环")
                return "rejected"
            stack.add(event_id)

            version = int(event["version"])
            logical_time = int(event["logical_time"])
            parent_version = event.get("parent_version")
            parent_node: Optional[Dict[str, Any]] = None
            if parent_version is not None:
                if not _is_int(parent_version):
                    reject(event, REJECT_PARENT_UNRESOLVABLE, f"父版本号 {parent_version!r} 不是整数")
                    stack.remove(event_id)
                    return "rejected"
                parent_event = entries_by_version.get(int(parent_version))
                if parent_event is None:
                    reject(
                        event,
                        REJECT_PARENT_UNRESOLVABLE,
                        f"父版本 {parent_version} 在配置 {config_id} 的可解析版本序列中不存在",
                    )
                    stack.remove(event_id)
                    return "rejected"
                parent_status = validate(parent_event, stack)
                if parent_status != "accepted":
                    reject(
                        event,
                        REJECT_PARENT_UNRESOLVABLE,
                        f"父版本 {parent_version} 未通过谱系校验，子版本 {version} 无法沿用",
                    )
                    stack.remove(event_id)
                    return "rejected"
                parent_node = accepted_nodes[int(parent_event["version"])]
                if logical_time <= int(parent_node["logical_time"]):
                    reject(
                        event,
                        REJECT_TIME_REGRESSION,
                        f"版本 {version} 提交时刻 {logical_time} 不晚于父版本 {parent_version} 的 {parent_node['logical_time']}",
                    )
                    stack.remove(event_id)
                    return "rejected"

            node = {
                "event_id": event_id,
                "config_id": config_id,
                "version": version,
                "logical_time": logical_time,
                "value": event.get("value"),
                "parent_version": (int(parent_version) if parent_version is not None else None),
                "source_event_id": (parent_node["event_id"] if parent_node else None),
                "operator": event.get("operator"),
                "note": event.get("note"),
            }
            accepted_nodes[version] = node
            status_by_event[event_id] = "accepted"
            stack.remove(event_id)
            return "accepted"

        for event in sorted(candidates, key=lambda item: (int(item.get("logical_time", 0)), str(item.get("event_id")))):
            if str(event.get("event_id")) not in status_by_event:
                validate(event, set())

        def chain_for(node: Dict[str, Any]) -> List[int]:
            chain: List[int] = []
            current: Optional[Dict[str, Any]] = node
            seen: set[int] = set()
            while current is not None and current["version"] not in seen:
                seen.add(int(current["version"]))
                chain.append(int(current["version"]))
                parent_version = current.get("parent_version")
                current = accepted_nodes.get(int(parent_version)) if parent_version is not None else None
            chain.reverse()
            return chain

        version_lineage = []
        for node in sorted(accepted_nodes.values(), key=lambda item: (item["logical_time"], item["version"], item["event_id"])):
            version_lineage.append({**node, "inheritance_chain": chain_for(node)})

        withdrawals: List[Dict[str, Any]] = []
        for event in sorted(
            sample.get("withdrawal_events", []),
            key=lambda item: (int(item.get("logical_time", 0)), str(item.get("event_id", ""))),
        ):
            if str(event.get("config_id")) != config_id:
                continue
            target_version = event.get("target_version")
            withdrawal = {
                "event_id": event.get("event_id"),
                "config_id": config_id,
                "logical_time": int(event["logical_time"]) if _is_int(event.get("logical_time")) else None,
                "target_version": target_version,
                "reason": event.get("reason"),
                "operator": event.get("operator"),
                "tombstone_id": f"TMB:{config_id}:{event.get('event_id')}",
                "within_cutoff": bool(_is_int(event.get("logical_time")) and int(event["logical_time"]) <= cutoff),
            }
            if _is_int(target_version) and int(target_version) not in accepted_nodes:
                rejection = {
                    "code": REJECT_WITHDRAW_TARGET,
                    "config_id": config_id,
                    "event_id": event.get("event_id"),
                    "version": target_version,
                    "logical_time": event.get("logical_time"),
                    "reason": f"撤回目标版本 {target_version} 不在已接受版本谱系中",
                }
                all_rejections.append(rejection)
                local_rejections.append(rejection)
                withdrawal["target_resolvable"] = False
            else:
                withdrawal["target_resolvable"] = True
            withdrawals.append(withdrawal)

        timeline: List[Dict[str, Any]] = []
        for node in accepted_nodes.values():
            timeline.append({
                "type": "submit",
                "logical_time": node["logical_time"],
                "event_id": node["event_id"],
                "version": node["version"],
            })
        for withdrawal in withdrawals:
            if withdrawal["within_cutoff"]:
                timeline.append({
                    "type": "withdraw",
                    "logical_time": withdrawal["logical_time"],
                    "event_id": withdrawal["event_id"],
                    "version": withdrawal["target_version"],
                })
        timeline.sort(key=lambda item: (item["logical_time"], str(item["event_id"])))

        current_state = "empty"
        current_effective: Optional[Dict[str, Any]] = None
        current_withdrawal: Optional[Dict[str, Any]] = None
        if timeline:
            last = timeline[-1]
            if last["type"] == "submit":
                node = accepted_nodes[int(last["version"])]
                current_state = "active"
                current_effective = {
                    "state": "active",
                    "version": node["version"],
                    "event_id": node["event_id"],
                    "logical_time": node["logical_time"],
                    "value": node["value"],
                    "source_version": node["parent_version"],
                    "source_event_id": node["source_event_id"],
                    "inheritance_chain": chain_for(node),
                }
            else:
                current_state = "withdrawn"
                current_withdrawal = next(
                    item for item in withdrawals if item["event_id"] == last["event_id"]
                )
                target_node = accepted_nodes.get(int(current_withdrawal["target_version"])) if _is_int(current_withdrawal.get("target_version")) else None
                current_effective = {
                    "state": "withdrawn",
                    "version": None,
                    "withdrawn_version": current_withdrawal.get("target_version"),
                    "withdrawal_event_id": current_withdrawal["event_id"],
                    "withdrawn_at": current_withdrawal["logical_time"],
                    "last_accepted_version": target_node["version"] if target_node else None,
                    "last_accepted_chain": chain_for(target_node) if target_node else [],
                }

        lineages[config_id] = {
            "config_id": config_id,
            "section_id": meta.get("section_id"),
            "key": meta.get("key"),
            "display_name": meta.get("display_name", config_id),
            "value_type": meta.get("value_type"),
            "unit": meta.get("unit"),
            "accepted_versions": version_lineage,
            "accepted_version_map": {str(version): node for version, node in accepted_nodes.items()},
            "withdrawals": withdrawals,
            "lifecycle_timeline": timeline,
            "current_state": current_state,
            "current_effective": current_effective,
            "current_version": (current_effective or {}).get("version"),
            "source_version": (current_effective or {}).get("source_version"),
            "inheritance_chain": (current_effective or {}).get("inheritance_chain", []),
            "rejections": sorted(local_rejections, key=lambda item: (str(item.get("event_id")), item.get("code", ""))),
        }

    rejection_codes = sorted({item["code"] for item in all_rejections})
    return {
        "evaluation_logical_time": cutoff,
        "configs": lineages,
        "rejections": sorted(all_rejections, key=lambda item: (str(item.get("config_id")), str(item.get("event_id")), item.get("code", ""))),
        "rejection_codes": rejection_codes,
        "summary": {
            "config_count": len(lineages),
            "accepted_version_count": sum(len(item["accepted_versions"]) for item in lineages.values()),
            "withdrawal_count": sum(len(item["withdrawals"]) for item in lineages.values()),
            "rejection_count": len(all_rejections),
        },
    }
