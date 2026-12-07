from __future__ import annotations

from typing import Any, Dict, List, Optional

from .ledger import append_cleanup_record, record_run, upsert_observation
from .subscriptions import terminal_read_map


STATUS_PROTECTED = "protected"
STATUS_CLEANABLE = "cleanable"
STATUS_DELAYED = "delayed"
STATUS_CLEANED = "cleaned"


def build_tombstone_report(
    sample: Dict[str, Any],
    lineage_report: Dict[str, Any],
    subscriptions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    now = int(lineage_report["evaluation_logical_time"])
    policy = sample.get("policy") or {}
    window = int(policy.get(
        "tombstone_window_ticks",
        policy.get("subscription_survival_window_ticks", 40),
    ))
    read_map = terminal_read_map(sample)
    subscription_by_terminal_config = {
        (str(item["terminal_id"]), str(item["config_id"])): item for item in subscriptions
    }
    alive_map = {
        key: item for key, item in subscription_by_terminal_config.items()
        if item.get("alive_at_cutoff")
    }
    withdrawal_raw = {
        str(event.get("event_id")): event for event in sample.get("withdrawal_events", [])
    }

    tombstones: List[Dict[str, Any]] = []
    for lineage_view in lineage_report["configs"].values():
        config_id = str(lineage_view["config_id"])
        for withdrawal in lineage_view.get("withdrawals", []):
            if not withdrawal.get("within_cutoff"):
                continue
            event_id = str(withdrawal["event_id"])
            raw_withdrawal = withdrawal_raw.get(event_id, {})
            target_version = withdrawal.get("target_version")
            covered_versions = raw_withdrawal.get("covered_versions")
            if not isinstance(covered_versions, list) or not covered_versions:
                covered_versions = [target_version] if isinstance(target_version, int) else []
            covered_set = {int(version) for version in covered_versions if isinstance(version, int)}
            withdrawn_at = int(withdrawal["logical_time"])
            window_elapsed = now - withdrawn_at >= window

            references: List[Dict[str, Any]] = []
            for terminal in sample.get("terminals", []):
                terminal_id = str(terminal.get("terminal_id", ""))
                read_version = read_map.get(terminal_id, {}).get(config_id)
                if not isinstance(read_version, int) or isinstance(read_version, bool):
                    continue
                if int(read_version) not in covered_set:
                    continue
                subscription = subscription_by_terminal_config.get((terminal_id, config_id))
                alive_subscription = alive_map.get((terminal_id, config_id))
                counted = alive_subscription is not None
                if subscription is None:
                    subscription_status = "missing_declaration"
                    expires_at = None
                    subscription_id = None
                else:
                    subscription_status = str(subscription.get("status"))
                    expires_at = subscription.get("expires_at")
                    subscription_id = subscription.get("subscription_id")

                current = lineage_view.get("current_effective") or {}
                alternative = None
                if current.get("state") == "active" and current.get("version") is not None:
                    alternative_version = int(current["version"])
                    if alternative_version not in covered_set:
                        target_node = lineage_view.get("accepted_version_map", {}).get(str(alternative_version), {})
                        alternative = {
                            "version": alternative_version,
                            "event_id": current.get("event_id"),
                            "logical_time": current.get("logical_time"),
                            "value": target_node.get("value") or current.get("value"),
                            "resolution": "LINEAGE_CURRENT_ACTIVE_VERSION",
                        }
                reference = {
                    "terminal_id": terminal_id,
                    "section_id": str(terminal.get("section_id") or lineage_view.get("section_id") or ""),
                    "terminal_name": terminal.get("name"),
                    "read_version": int(read_version),
                    "subscription_id": subscription_id,
                    "subscription_status": subscription_status,
                    "subscription_expires_at": expires_at,
                    "counted_in_refcount": counted,
                    "reference_basis": (
                        "存活订阅且终端读版本命中墓碑覆盖版本"
                        if counted else
                        f"订阅状态为 {subscription_status}，不计入存活引用计数，但作为清理时残留读引用扫描"
                    ),
                    "alternative": alternative,
                }
                references.append(reference)

            references.sort(key=lambda item: (item["section_id"], item["terminal_id"], item["read_version"]))
            live_refs = [ref for ref in references if ref["counted_in_refcount"]]
            residual_refs = list(references)
            alternative_ok = all(ref["alternative"] is not None for ref in residual_refs)

            reason_codes: List[str] = []
            protection_reasons: List[Dict[str, Any]] = []
            delay_reasons: List[Dict[str, Any]] = []

            if live_refs:
                status = STATUS_PROTECTED
                decision_code = "LIVE_READ_REFERENCE"
                reason_codes.append("LIVE_READ_REFERENCE")
                for ref in live_refs:
                    protection_reasons.append({
                        "code": "LIVE_READ_REFERENCE",
                        "terminal_id": ref["terminal_id"],
                        "section_id": ref["section_id"],
                        "read_version": ref["read_version"],
                        "subscription_expires_at": ref["subscription_expires_at"],
                        "basis": (
                            f"终端 {ref['terminal_id']} 的存活订阅 {ref['subscription_id']} "
                            f"仍读取被撤回版本 v{ref['read_version']}，订阅有效期至逻辑时刻 "
                            f"{ref['subscription_expires_at']}"
                        ),
                    })
            elif not window_elapsed:
                status = STATUS_PROTECTED
                decision_code = "SUBSCRIPTION_WINDOW_NOT_ELAPSED"
                reason_codes.append("SUBSCRIPTION_WINDOW_NOT_ELAPSED")
                protection_reasons.append({
                    "code": "SUBSCRIPTION_WINDOW_NOT_ELAPSED",
                    "basis": (
                        f"撤回时刻 {withdrawn_at} 距核算时刻 {now} 为 {now - withdrawn_at} ticks，"
                        f"未超过订阅存续/墓碑保留窗口 {window} ticks"
                    ),
                })
            elif not alternative_ok:
                status = STATUS_DELAYED
                decision_code = "ALTERNATIVE_CONFIG_MISSING"
                reason_codes.append("ALTERNATIVE_CONFIG_MISSING")
                for ref in residual_refs:
                    if ref["alternative"] is None:
                        delay_reasons.append({
                            "code": "ALTERNATIVE_CONFIG_MISSING",
                            "terminal_id": ref["terminal_id"],
                            "section_id": ref["section_id"],
                            "read_version": ref["read_version"],
                            "subscription_status": ref["subscription_status"],
                            "basis": (
                                f"终端 {ref['terminal_id']} 仍引用旧读版本 v{ref['read_version']}，"
                                "但版本谱系中没有撤回后的活跃替代配置"
                            ),
                        })
            else:
                status = STATUS_CLEANABLE
                decision_code = "REF_COUNT_ZERO_WINDOW_ELAPSED"
                reason_codes.append("REF_COUNT_ZERO_WINDOW_ELAPSED")

            if not window_elapsed and status == STATUS_CLEANABLE:
                status = STATUS_PROTECTED
                decision_code = "SUBSCRIPTION_WINDOW_NOT_ELAPSED"

            tombstone = {
                "tombstone_id": f"TMB:{config_id}:{event_id}",
                "config_id": config_id,
                "section_id": lineage_view.get("section_id"),
                "withdrawal_event_id": event_id,
                "withdrawn_at": withdrawn_at,
                "withdrawal_reason": withdrawal.get("reason"),
                "target_version": target_version,
                "covered_versions": sorted(covered_set),
                "window_ticks": window,
                "window_elapsed": window_elapsed,
                "evaluation_logical_time": now,
                "status": status,
                "decision_code": decision_code,
                "reason_codes": reason_codes,
                "protection_reasons": protection_reasons,
                "delay_reasons": delay_reasons,
                "references": references,
                "live_refs": live_refs,
                "live_ref_count": len(live_refs),
                "residual_references": residual_refs,
                "residual_reference_count": len(residual_refs),
                "alternative_ok": alternative_ok,
                "cleanup": None,
            }
            tombstones.append(tombstone)

    tombstones.sort(key=lambda item: (item["withdrawn_at"], item["tombstone_id"]))
    status_counts = {
        STATUS_PROTECTED: 0,
        STATUS_CLEANABLE: 0,
        STATUS_DELAYED: 0,
        STATUS_CLEANED: 0,
    }
    for tombstone in tombstones:
        status_counts[tombstone["status"]] = status_counts.get(tombstone["status"], 0) + 1

    return {
        "evaluation_logical_time": now,
        "window_ticks": window,
        "tombstones": tombstones,
        "protected_tombstones": [item for item in tombstones if item["status"] == STATUS_PROTECTED],
        "cleanable_tombstones": [item for item in tombstones if item["status"] == STATUS_CLEANABLE],
        "delayed_tombstones": [item for item in tombstones if item["status"] == STATUS_DELAYED],
        "cleaned_tombstones": [item for item in tombstones if item["status"] == STATUS_CLEANED],
        "summary": {
            "tombstone_count": len(tombstones),
            "protected_count": status_counts[STATUS_PROTECTED],
            "cleanable_count": status_counts[STATUS_CLEANABLE],
            "delayed_count": status_counts[STATUS_DELAYED],
            "cleaned_count": status_counts[STATUS_CLEANED],
            "live_reference_total": sum(item["live_ref_count"] for item in tombstones),
            "residual_reference_total": sum(item["residual_reference_count"] for item in tombstones),
        },
    }


def build_cleanup_record(tombstone: Dict[str, Any], now: int) -> Dict[str, Any]:
    residual = tombstone.get("residual_references", [])
    if residual:
        note = (
            f"引用计数已归零且保留窗口超过 {tombstone['window_ticks']} ticks；"
            f"清理扫描发现 {len(residual)} 个终端仍保留旧读版本引用，"
            "全部可从版本谱系取得替代配置，已随账目保留残留说明。"
        )
    else:
        note = "引用计数归零、订阅存续窗口已超过，且未发现任何残留旧读版本引用。"
    return {
        "cleanup_id": f"CLN:{tombstone['tombstone_id']}",
        "tombstone_id": tombstone["tombstone_id"],
        "config_id": tombstone["config_id"],
        "withdrawal_event_id": tombstone["withdrawal_event_id"],
        "withdrawn_at": tombstone["withdrawn_at"],
        "cleaned_at_logical_time": int(now),
        "cleanup_reason": "LIVE_REF_COUNT_ZERO_AND_SUBSCRIPTION_WINDOW_ELAPSED",
        "live_ref_count_at_cleanup": int(tombstone.get("live_ref_count", 0)),
        "residual_references": residual,
        "alternative_resolutions": [
            {
                "terminal_id": ref["terminal_id"],
                "read_version": ref["read_version"],
                "alternative_version": (ref.get("alternative") or {}).get("version"),
                "alternative_event_id": (ref.get("alternative") or {}).get("event_id"),
            }
            for ref in residual
        ],
        "residual_reference_note": note,
    }


def apply_ledger(ledger: Dict[str, Any], report: Dict[str, Any], reused_existing_ledger: bool) -> Dict[str, Any]:
    now = int(report["evaluation_logical_time"])
    newly_cleaned: List[str] = []
    report["cleanable_candidates"] = [
        {
            "tombstone_id": tombstone["tombstone_id"],
            "config_id": tombstone["config_id"],
            "section_id": tombstone.get("section_id"),
            "withdrawal_event_id": tombstone["withdrawal_event_id"],
            "withdrawn_at": tombstone["withdrawn_at"],
            "target_version": tombstone.get("target_version"),
            "live_ref_count": tombstone["live_ref_count"],
            "window_elapsed": tombstone["window_elapsed"],
            "alternative_ok": tombstone["alternative_ok"],
            "evaluation_decision_code": tombstone["decision_code"],
        }
        for tombstone in report["tombstones"]
        if tombstone["status"] == STATUS_CLEANABLE
    ]
    report["summary"]["evaluated_cleanable_count"] = len(report["cleanable_candidates"])

    for tombstone in report["tombstones"]:
        tombstone_id = str(tombstone["tombstone_id"])
        existing = ledger.get("tombstones", {}).get(tombstone_id)
        existing_cleanup = existing.get("cleanup_record") if existing else None

        if existing_cleanup is not None:
            tombstone["status"] = STATUS_CLEANED
            tombstone["decision_code"] = "CLEANED_IN_PRIOR_RUN"
            tombstone["cleanup"] = existing_cleanup
            tombstone["rerun_skipped_cleanup"] = True
            upsert_observation(ledger, tombstone)
            continue

        upsert_observation(ledger, tombstone)
        if tombstone["status"] == STATUS_CLEANABLE:
            cleanup = build_cleanup_record(tombstone, now)
            added = append_cleanup_record(ledger, cleanup)
            if added:
                tombstone["pre_cleanup_decision_code"] = tombstone["decision_code"]
                tombstone["status"] = STATUS_CLEANED
                tombstone["decision_code"] = "CLEANED"
                tombstone["cleanup"] = cleanup
                newly_cleaned.append(tombstone_id)
            upsert_observation(ledger, tombstone)

    record_run(ledger, now, newly_cleaned, reused_existing_ledger)

    status_counts = {
        STATUS_PROTECTED: 0,
        STATUS_CLEANABLE: 0,
        STATUS_DELAYED: 0,
        STATUS_CLEANED: 0,
    }
    for tombstone in report["tombstones"]:
        status_counts[tombstone["status"]] = status_counts.get(tombstone["status"], 0) + 1
    report["summary"].update({
        "protected_count": status_counts[STATUS_PROTECTED],
        "cleanable_count": status_counts[STATUS_CLEANABLE],
        "delayed_count": status_counts[STATUS_DELAYED],
        "cleaned_count": status_counts[STATUS_CLEANED],
        "newly_cleaned_count": len(newly_cleaned),
        "newly_cleaned_tombstone_ids": newly_cleaned,
        "reused_existing_ledger": reused_existing_ledger,
    })
    report["protected_tombstones"] = [
        item for item in report["tombstones"] if item["status"] == STATUS_PROTECTED
    ]
    report["cleanable_tombstones"] = [
        item for item in report["tombstones"] if item["status"] == STATUS_CLEANABLE
    ]
    report["delayed_tombstones"] = [
        item for item in report["tombstones"] if item["status"] == STATUS_DELAYED
    ]
    report["cleaned_tombstones"] = [
        item for item in report["tombstones"] if item["status"] == STATUS_CLEANED
    ]
    return ledger
