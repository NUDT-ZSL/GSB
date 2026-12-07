"""需求 8：独立参考实现（基准 oracle）。

本模块刻意不复用 catalog/closure/expiry/reclaim 的任何归并逻辑，而是从原始
JSON 文件出发用最直白的集合/循环重算一遍“引用闭包 + 终止分片目录 + 裁决”，
作为逐分片核对的基准。generator 内嵌的 expectations.json 即由本基准生成，
verify 再把流水线结果与本基准、内嵌预期三方比对。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .io_utils import read_json
from .timeutil import add_hours, canonical_shard_id, format_time, parse_time


def _reports(sessions_doc: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in sessions_doc.get("reports", []) or []:
        rows.append(dict(row))
    for session in sessions_doc.get("sessions", []) or []:
        for shard in session.get("shards", []) or []:
            row = dict(shard)
            row.setdefault("session_id", session.get("session_id"))
            row.setdefault("station_id", session.get("station_id"))
            rows.append(row)
    return rows


def _ref_id(ref: Any) -> str | None:
    if isinstance(ref, str):
        return ref
    if isinstance(ref, dict):
        return ref.get("shard_id") or ref.get("id")
    return None


def baseline_from_dir(input_dir: Path | str) -> dict[str, Any]:
    input_dir = Path(input_dir)
    sessions_doc = read_json(input_dir / "sessions.json")
    objects_doc = read_json(input_dir / "objects.json")
    policies_doc = read_json(input_dir / "policies.json")
    capacity_doc = read_json(input_dir / "capacity.json")

    # ---- 终止分片目录：(session,index) -> 最晚上报 ----
    winners: dict[tuple[str, int], dict[str, Any]] = {}
    order_seen: dict[tuple[str, int], int] = {}
    station_of: dict[str, str | None] = {}
    for order, row in enumerate(_reports(sessions_doc)):
        sid = str(row["session_id"])
        idx = int(row["shard_index"])
        moment = parse_time(row["logical_time"])
        station = row.get("station_id")
        station_of.setdefault(sid, station)
        key = (sid, idx)
        order_seen[key] = order
        old = winners.get(key)
        if old is None or (moment, order) > (old["_time"], old["_order"]):
            winners[key] = {
                "shard_id": str(row.get("shard_id") or canonical_shard_id(sid, idx)),
                "session_id": sid,
                "station_id": station or station_of.get(sid),
                "shard_index": idx,
                "bytes": int(row["bytes"]),
                "_time": moment,
                "_order": order,
            }

    shards: dict[str, dict[str, Any]] = {w["shard_id"]: w for w in winners.values()}
    session_shards: dict[str, list[str]] = {}
    for shard in shards.values():
        session_shards.setdefault(shard["session_id"], []).append(shard["shard_id"])

    # ---- 对象引用闭包（含 composed_of 传递）----
    objects = objects_doc.get("objects", []) or []
    direct: dict[str, set[str]] = {}
    composed: dict[str, list[str]] = {}
    for obj in objects:
        oid = str(obj["object_id"])
        direct[oid] = {_ref_id(r) for r in obj.get("references", []) or [] if _ref_id(r)}
        composed[oid] = [str(x) for x in obj.get("composed_of", []) or []]

    closure: dict[str, set[str]] = {}

    def reach(oid: str, trail: tuple[str, ...] = ()) -> set[str]:
        if oid in closure:
            return closure[oid]
        if oid in trail:  # 组合环保护：按直接声明收口
            return set(direct.get(oid, set()))
        reached = set(direct.get(oid, set()))
        for child in composed.get(oid, []):
            reached |= reach(child, trail + (oid,))
        closure[oid] = reached
        return reached

    for oid in direct:
        reach(oid)

    shard_object_sources: dict[str, set[str]] = {sid: set() for sid in shards}
    for oid, refs in closure.items():
        for sid in refs:
            if sid in shard_object_sources:
                shard_object_sources[sid].add(oid)

    # ---- 策略保护 ----
    shard_policy_sources: dict[str, list[tuple[str, str]]] = {sid: [] for sid in shards}
    for rule in policies_doc.get("rules", []) or []:
        if rule.get("enabled", True) is False or rule.get("protect", True) is False:
            continue
        pid = str(rule["policy_id"])
        version = str(rule["version"])
        sel = rule.get("selector") or {}
        for sid, shard in shards.items():
            ok = True
            if sel.get("all_sessions") is not True and not sel:
                ok = True
            if "session_ids" in sel and shard["session_id"] not in {str(x) for x in sel["session_ids"]}:
                ok = False
            if ok and sel.get("session_prefix") and not shard["session_id"].startswith(str(sel["session_prefix"])):
                ok = False
            if ok and "station_ids" in sel and shard["station_id"] not in {str(x) for x in sel["station_ids"]}:
                ok = False
            if ok and "shard_ids" in sel and sid not in {str(x) for x in sel["shard_ids"]}:
                ok = False
            if ok and sel.get("shard_prefix") and not sid.startswith(str(sel["shard_prefix"])):
                ok = False
            if ok:
                shard_policy_sources[sid].append((pid, version))

    # ---- 过期窗口 ----
    as_of = parse_time(capacity_doc["as_of"])
    default_hours = float(capacity_doc.get("default_retention_hours", 720))
    session_last: dict[str, Any] = {}
    for sid, ids in session_shards.items():
        session_last[sid] = max(shards[x]["_time"] for x in ids)

    session_expired: dict[str, bool] = {}
    session_deadline: dict[str, str] = {}
    for sid, last in session_last.items():
        hours = default_hours
        for rule in policies_doc.get("rules", []) or []:
            if rule.get("enabled", True) is False or rule.get("retention_hours") is None:
                continue
            sel = rule.get("selector") or {}
            dims = {k: v for k, v in sel.items() if k in ("all_sessions", "session_ids", "session_prefix", "station_ids")}
            matched = True
            if not dims:
                matched = False
            if dims.get("all_sessions") is not True and "session_ids" in dims and sid not in {str(x) for x in dims["session_ids"]}:
                matched = False
            if matched and dims.get("session_prefix") and not sid.startswith(str(dims["session_prefix"])):
                matched = False
            if matched and "station_ids" in dims and station_of.get(sid) not in {str(x) for x in dims["station_ids"]}:
                matched = False
            if matched:
                hours = max(hours, float(rule["retention_hours"]))
        deadline = add_hours(last, hours)
        session_deadline[sid] = format_time(deadline)
        session_expired[sid] = as_of >= deadline

    # ---- 逐分片裁决与回收排序 ----
    baseline_shards: dict[str, dict[str, Any]] = {}
    candidates: list[tuple[Any, str]] = []
    for sid, shard in shards.items():
        obj_src = sorted(shard_object_sources.get(sid, set()))
        pol_src = sorted(set(shard_policy_sources.get(sid, [])))
        protected = bool(obj_src or pol_src)
        expired = session_expired[shard["session_id"]]
        reclaim = expired and not protected
        if reclaim:
            candidates.append((shard["_time"], sid))
        if obj_src and pol_src:
            code = "RETAIN_MULTI_SOURCE_PROTECTED"
        elif obj_src:
            code = "RETAIN_OBJECT_REFERENCE"
        elif pol_src:
            code = "RETAIN_POLICY_RULE"
        elif reclaim:
            code = "RECLAIM_EXPIRED_UNPROTECTED"
        else:
            code = "RETAIN_WITHIN_RETENTION_WINDOW"
        baseline_shards[sid] = {
            "shard_id": sid,
            "session_id": shard["session_id"],
            "bytes": shard["bytes"],
            "last_active_at": format_time(shard["_time"]),
            "expired": expired,
            "protected": protected,
            "decision": "reclaim" if reclaim else "retain",
            "reason_code": code,
            "object_sources": obj_src,
            "policy_sources": [{"policy_id": p, "version": v} for p, v in pol_src],
            "source_keys": sorted(
                [("object", o, None) for o in obj_src]
                + [("policy", p, v) for p, v in pol_src]
            ),
            "retention_deadline": session_deadline[shard["session_id"]],
        }

    candidates.sort(key=lambda item: (item[0], item[1]))
    reclaim_ids = [sid for _t, sid in candidates]
    used = sum(s["bytes"] for s in shards.values())
    reclaim_bytes = sum(shards[sid]["bytes"] for sid in reclaim_ids)
    cap = int(capacity_doc["capacity_bytes"])
    post = used - reclaim_bytes
    accounting = {
        "capacity_bytes": cap,
        "current_used_bytes": used,
        "reclaimable_bytes": reclaim_bytes,
        "after_reclaim_used_bytes": post,
        "after_reclaim_gap_bytes": max(0, post - cap),
        "compliant_after_full_reclaim": post <= cap,
    }
    return {
        "schema": "heat-reclaim/reference-baseline/v1",
        "input_dir": str(input_dir),
        "shard_count": len(shards),
        "session_count": len(session_shards),
        "protected_ids": sorted(sid for sid, b in baseline_shards.items() if b["protected"]),
        "expired_session_ids": sorted(sid for sid, ok in session_expired.items() if ok),
        "blocked_session_ids": sorted(
            sid
            for sid in session_expired
            if session_expired[sid]
            and any(
                baseline_shards[sid2]["protected"]
                for sid2 in session_shards[sid]
            )
        ),
        "reclaim_ids": reclaim_ids,
        "accounting": accounting,
        "shards": baseline_shards,
    }


def _source_keys_from_report(decision: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    keys = []
    for src in decision.get("protection_sources", []):
        keys.append((src["kind"], src["source_id"], src.get("version")))
    return sorted(keys)


def compare_with_report(
    report: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    """逐分片比对流水线报告与基准，返回全部差异与首个不一致分片。"""
    actual_decisions = report["shard_decisions"]
    mismatches: list[dict[str, Any]] = []
    compared = 0

    all_ids = sorted(set(actual_decisions) | set(baseline["shards"]))
    for shard_id in all_ids:
        actual = actual_decisions.get(shard_id)
        expected = baseline["shards"].get(shard_id)
        if actual is None or expected is None:
            mismatches.append(
                {
                    "shard_id": shard_id,
                    "field": "presence",
                    "expected": "present" if expected else "absent",
                    "actual": "present" if actual else "absent",
                    "reason": "分片目录集合不一致（流水线与基准的终止分片目录不同）",
                }
            )
            continue
        compared += 1
        field_checks = [
            ("decision", expected["decision"], actual["decision"]),
            ("reason_code", expected["reason_code"], actual["reason_code"]),
            ("bytes", expected["bytes"], actual["bytes"]),
            ("last_active_at", expected["last_active_at"], actual["last_active_at"]),
            ("expired", expected["expired"], actual["expired"]),
            ("protected", expected["protected"], actual["protected"]),
            (
                "source_keys",
                [list(k) for k in expected["source_keys"]],
                [list(k) for k in _source_keys_from_report(actual)],
            ),
            ("retention_deadline", expected["retention_deadline"], actual["retention_deadline"]),
        ]
        for field, expected_value, actual_value in field_checks:
            if expected_value != actual_value:
                mismatches.append(
                    {
                        "shard_id": shard_id,
                        "field": field,
                        "expected": expected_value,
                        "actual": actual_value,
                        "reason": f"分片 {shard_id} 的 {field} 与独立基准不一致",
                    }
                )

    # 全局清单顺序与容量账目。
    actual_order = report["reclaim_plan"]["reclaim_ids"]
    if actual_order != baseline["reclaim_ids"]:
        mismatches.append(
            {
                "shard_id": None,
                "field": "reclaim_order",
                "expected": baseline["reclaim_ids"],
                "actual": actual_order,
                "reason": "可回收清单顺序/成员与基准不一致",
            }
        )
    acc = report["reclaim_plan"]["capacity_accounting"]
    for field, expected_key in [
        ("current_used_bytes", "current_used_bytes"),
        ("reclaimable_bytes", "reclaimable_bytes"),
        ("after_reclaim_used_bytes", "after_reclaim_used_bytes"),
        ("after_reclaim_gap_bytes", "after_reclaim_gap_bytes"),
        ("compliant_after_full_reclaim", "compliant_after_full_reclaim"),
    ]:
        if acc.get(field) != baseline["accounting"][expected_key]:
            mismatches.append(
                {
                    "shard_id": None,
                    "field": f"accounting.{field}",
                    "expected": baseline["accounting"][expected_key],
                    "actual": acc.get(field),
                    "reason": f"容量账目 {field} 与基准不一致",
                }
            )

    first = mismatches[0] if mismatches else None
    return {
        "match": not mismatches,
        "compared_shards": compared,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "first_mismatch": first,
    }


def load_expectations(path: Path | str) -> dict[str, Any]:
    return read_json(path)


def dump_baseline(baseline: dict[str, Any]) -> str:
    return json.dumps(baseline, ensure_ascii=False, indent=2, sort_keys=True)
