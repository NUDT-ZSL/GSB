from __future__ import annotations

from typing import Any, Dict, List

from .generator import generate_sample


def _check(checks: List[Dict[str, Any]], name: str, passed: bool, expected: Any, actual: Any, message: str = "") -> None:
    checks.append({
        "name": name,
        "passed": bool(passed),
        "message": message or ("通过" if passed else "不一致"),
        "expected": expected,
        "actual": actual,
    })


def verify_against_truth(
    sample: Dict[str, Any],
    truth: Dict[str, Any],
    lineage_report: Dict[str, Any],
    notification_report: Dict[str, Any],
    tombstone_report: Dict[str, Any],
    reconciliation: Dict[str, Any],
    ledger: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    seed = int(truth.get("seed", sample.get("generator", {}).get("seed", 0)))

    regenerated = generate_sample(seed)
    _check(
        checks,
        "generator_deterministic_reproduction",
        regenerated == sample,
        "fixed-seed generator reproduces loaded sample exactly",
        f"seed={seed}; events={len(regenerated.get('version_events', []))}",
        "固定种子重新生成的样本与输入样本完全一致" if regenerated == sample else "固定种子复现样本与输入不一致",
    )

    expected_lineage = truth.get("expected_lineage", {})
    for config_id, expected in expected_lineage.items():
        actual = lineage_report["configs"].get(config_id)
        if actual is None:
            _check(checks, f"lineage_present:{config_id}", False, expected, None, "缺少配置谱系")
            continue
        _check(
            checks,
            f"lineage_state:{config_id}",
            actual.get("current_state") == expected["current_state"],
            expected["current_state"], actual.get("current_state"),
        )
        _check(
            checks,
            f"lineage_current_version:{config_id}",
            actual.get("current_version") == expected["current_version"],
            expected["current_version"], actual.get("current_version"),
        )
        _check(
            checks,
            f"lineage_source_version:{config_id}",
            actual.get("source_version") == expected.get("source_version"),
            expected.get("source_version"), actual.get("source_version"),
        )
        _check(
            checks,
            f"lineage_chain:{config_id}",
            list(actual.get("inheritance_chain", [])) == list(expected.get("inheritance_chain", [])),
            expected.get("inheritance_chain"), actual.get("inheritance_chain"),
        )
        actual_versions = sorted(int(node["version"]) for node in actual.get("accepted_versions", []))
        expected_versions = sorted(int(version) for version in expected.get("accepted_versions", []))
        _check(
            checks,
            f"lineage_accepted_versions:{config_id}",
            actual_versions == expected_versions,
            expected_versions, actual_versions,
        )
        actual_rejections = {
            str(item.get("event_id")): str(item.get("code"))
            for item in actual.get("rejections", [])
        }
        expected_rejections = {
            str(item["event_id"]): str(item["code"])
            for item in expected.get("rejections", [])
        }
        _check(
            checks,
            f"lineage_rejection_codes:{config_id}",
            actual_rejections == expected_rejections,
            expected_rejections, actual_rejections,
            "重复版本、父版本不可解析、时刻倒退拒绝码与真值一致",
        )

    expected_notifications = truth.get("expected_notifications", [])
    actual_notifications = notification_report.get("notifications", [])
    expected_keys = {
        (item["terminal_id"], item["config_id"], item["kind"], item.get("from_version"),
         item.get("to_version"), item["decision_event_id"], item["decision_logical_time"],
         item["decision_basis_code"])
        for item in expected_notifications
    }
    actual_keys = {
        (item["terminal_id"], item["config_id"], item["kind"], item.get("from_version"),
         item.get("to_version"), item["decision_event_id"], item["decision_logical_time"],
         item["decision_basis_code"])
        for item in actual_notifications
    }
    _check(
        checks,
        "notification_set_and_adjudication",
        expected_keys == actual_keys and len(actual_notifications) == len(expected_notifications),
        sorted(expected_keys), sorted(actual_keys),
        "差异通知的终端、类别、版本、裁决事件、逻辑时刻和裁决依据完全匹配",
    )
    for kind, expected_count in [("add", 1), ("modify", 2), ("withdraw", 3)]:
        actual_count = notification_report["summary"][f"{kind}_count"]
        _check(
            checks,
            f"notification_group_count:{kind}",
            actual_count == expected_count,
            expected_count, actual_count,
        )

    expected_tombstones = truth.get("expected_tombstones", {})
    actual_tombstones = {item["tombstone_id"]: item for item in tombstone_report.get("tombstones", [])}
    _check(
        checks,
        "tombstone_id_set",
        set(expected_tombstones) == set(actual_tombstones),
        sorted(expected_tombstones), sorted(actual_tombstones),
    )
    for tombstone_id, expected in expected_tombstones.items():
        actual = actual_tombstones.get(tombstone_id)
        if actual is None:
            _check(checks, f"tombstone_present:{tombstone_id}", False, expected, None)
            continue
        _check(
            checks,
            f"tombstone_withdrawn_at:{tombstone_id}",
            actual.get("withdrawn_at") == expected["withdrawn_at"],
            expected["withdrawn_at"], actual.get("withdrawn_at"),
        )
        _check(
            checks,
            f"tombstone_refcount:{tombstone_id}",
            actual.get("live_ref_count") == expected["live_ref_count"],
            expected["live_ref_count"], actual.get("live_ref_count"),
        )
        _check(
            checks,
            f"tombstone_status:{tombstone_id}",
            actual.get("status") == expected["status"],
            expected["status"], actual.get("status"),
            "保护、清理或延迟分支与真值一致",
        )
        protected_ids = sorted(ref["terminal_id"] for ref in actual.get("live_refs", []))
        _check(
            checks,
            f"tombstone_protected_terminals:{tombstone_id}",
            protected_ids == sorted(expected.get("protected_terminal_ids", [])),
            expected.get("protected_terminal_ids", []), protected_ids,
        )
        residual_ids = sorted(ref["terminal_id"] for ref in actual.get("residual_references", []))
        _check(
            checks,
            f"tombstone_residual_terminals:{tombstone_id}",
            residual_ids == sorted(expected.get("residual_terminal_ids", [])),
            expected.get("residual_terminal_ids", []), residual_ids,
        )
        _check(
            checks,
            f"tombstone_alternative_ok:{tombstone_id}",
            bool(actual.get("alternative_ok")) == bool(expected.get("alternative_ok")),
            expected.get("alternative_ok"), actual.get("alternative_ok"),
        )
        cleaned_at = (actual.get("cleanup") or {}).get("cleaned_at_logical_time")
        _check(
            checks,
            f"tombstone_cleanup_time:{tombstone_id}",
            cleaned_at == expected.get("cleaned_at_logical_time"),
            expected.get("cleaned_at_logical_time"), cleaned_at,
        )
        if expected.get("residual_alternative"):
            wanted = expected["residual_alternative"]
            matching_ref = next(
                (ref for ref in actual.get("residual_references", [])
                 if ref["terminal_id"] == wanted["terminal_id"]),
                None,
            )
            alternative = (matching_ref or {}).get("alternative") or {}
            _check(
                checks,
                f"tombstone_residual_alternative:{tombstone_id}",
                alternative.get("version") == wanted["version"]
                and alternative.get("event_id") == wanted["event_id"],
                wanted, alternative,
            )

    if ledger is not None:
        cleanup_ids = [record.get("tombstone_id") for record in ledger.get("cleanup_records", [])]
        _check(
            checks,
            "ledger_no_duplicate_cleanup",
            len(cleanup_ids) == len(set(cleanup_ids)),
            "unique tombstone cleanup records", cleanup_ids,
            "重复运行不得为同一墓碑追加第二条清理记录",
        )
        expected_cleaned = sorted(
            tid for tid, item in expected_tombstones.items()
            if item.get("status") == "cleaned"
        )
        _check(
            checks,
            "ledger_cleanup_records",
            sorted(cleanup_ids) == expected_cleaned,
            expected_cleaned, sorted(cleanup_ids),
        )

    expected_reconciliation = truth.get("expected_reconciliation", {})
    actual_inconsistent = {
        (item["terminal_id"], item["config_id"]): item["attribution"]
        for item in reconciliation.get("inconsistent_items", [])
    }
    expected_inconsistent = {
        (item["terminal_id"], item["config_id"]): item["attribution"]
        for item in expected_reconciliation.get("inconsistent", [])
    }
    _check(
        checks,
        "reconciliation_attribution_set",
        actual_inconsistent == expected_inconsistent,
        {f"{k[0]}|{k[1]}": v for k, v in expected_inconsistent.items()},
        {f"{k[0]}|{k[1]}": v for k, v in actual_inconsistent.items()},
        "三类归因断面/终端清单与真值一致",
    )
    _check(
        checks,
        "reconciliation_consistent_active_count",
        reconciliation.get("consistent_count") == expected_reconciliation.get("consistent_active_count"),
        expected_reconciliation.get("consistent_active_count"),
        reconciliation.get("consistent_count"),
    )

    passed = all(check["passed"] for check in checks)
    return {
        "passed": passed,
        "seed": seed,
        "check_total": len(checks),
        "check_passed": sum(1 for check in checks if check["passed"]),
        "check_failed": sum(1 for check in checks if not check["passed"]),
        "checks": checks,
    }
