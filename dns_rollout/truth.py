"""Verify analysis results against the generator's embedded causal truth."""

from __future__ import annotations

from typing import Any


def _check(truth_id: str, kind: str, passed: bool, expected: Any, actual: Any,
           failures: list[str] | None = None) -> dict[str, Any]:
    return {
        "truth_id": truth_id,
        "kind": kind,
        "passed": bool(passed),
        "expected": expected,
        "actual": actual,
        "failures": failures or ([] if passed else ["期望值与实际结果不一致"]),
    }


def check_truth(result: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    decisions = {
        (decision.get("release_id"), decision.get("batch_id")): decision
        for decision in result.get("batch_decisions", [])
    }
    chains = {
        (chain.get("release_id"), chain.get("alert_id"), chain.get("instance_id")): chain
        for chain in result.get("causal_chains", [])
    }
    pairs = {
        (pair.get("release_id"), pair.get("alert_id"), pair.get("instance_id")): pair
        for pair in result.get("associations", [])
    }

    for spec in truth.get("truths", []):
        kind = spec.get("kind")
        truth_id = spec.get("truth_id", kind or "truth")

        if kind == "probe_failure_causes_alert":
            decision = decisions.get((spec["release_id"], spec["batch_id"]))
            chain = chains.get((spec["release_id"], spec["alert_id"], spec["instance_id"]))
            pair = pairs.get((spec["release_id"], spec["alert_id"], spec["instance_id"]))
            failures: list[str] = []
            if pair is None:
                failures.append("未找到告警-实例-批次关联对")
            if chain is None:
                failures.append("未找到因果判定记录")
            if decision is None:
                failures.append("未找到批次裁决")
            if decision and decision.get("decision") != spec["expected_decision"]:
                failures.append(
                    f"裁决期望 {spec['expected_decision']}，实际 {decision.get('decision')}"
                )
            if chain and chain.get("causal_status") != spec["expected_causal_status"]:
                failures.append(
                    f"因果状态期望 {spec['expected_causal_status']}，实际 {chain.get('causal_status')}"
                )
            confidence = (chain or {}).get("confidence_score") or 0
            if chain and confidence < spec.get("expected_min_confidence", 0):
                failures.append(f"置信度 {confidence} 低于期望 {spec['expected_min_confidence']}")
            if chain and chain.get("probe_failure_count_before_alert") != spec.get(
                "expected_probe_failure_count_before_alert",
                chain.get("probe_failure_count_before_alert"),
            ):
                failures.append("告警前探测失败次数与真值不符")
            checks.append(
                _check(
                    truth_id, kind, not failures,
                    {
                        "decision": spec["expected_decision"],
                        "causal_status": spec["expected_causal_status"],
                        "min_confidence": spec.get("expected_min_confidence"),
                        "associated": spec.get("expected_associated", True),
                    },
                    {
                        "decision": (decision or {}).get("decision"),
                        "causal_status": (chain or {}).get("causal_status"),
                        "confidence": confidence,
                        "pair_id": (pair or {}).get("pair_id"),
                        "chain_id": (chain or {}).get("chain_id"),
                    },
                    failures,
                )
            )

        elif kind == "alert_before_ready":
            decision = decisions.get((spec["release_id"], spec["batch_id"]))
            chain = chains.get((spec["release_id"], spec["alert_id"], spec["instance_id"]))
            pair = pairs.get((spec["release_id"], spec["alert_id"], spec["instance_id"]))
            failures = []
            if pair is None and spec.get("expected_associated"):
                failures.append("时序样本应建立关联对")
            if not chain or chain.get("causal_status") != spec["expected_causal_status"]:
                failures.append("因果判定应为 not_established")
            if chain and chain.get("causal_code") != spec.get("expected_reason_code"):
                failures.append(
                    f"时序原因码期望 {spec.get('expected_reason_code')}，实际 {chain.get('causal_code')}"
                )
            if decision and decision.get("decision") != spec["expected_decision"]:
                failures.append(
                    f"裁决期望 {spec['expected_decision']}，实际 {decision.get('decision')}"
                )
            checks.append(
                _check(
                    truth_id, kind, not failures,
                    {
                        "associated": spec.get("expected_associated"),
                        "causal_status": spec["expected_causal_status"],
                        "reason_code": spec.get("expected_reason_code"),
                        "decision": spec["expected_decision"],
                    },
                    {
                        "pair_id": (pair or {}).get("pair_id"),
                        "causal_status": (chain or {}).get("causal_status"),
                        "reason_code": (chain or {}).get("causal_code"),
                        "conclusion": (chain or {}).get("conclusion"),
                        "decision": (decision or {}).get("decision"),
                    },
                    failures,
                )
            )

        elif kind == "cross_batch_simultaneous_alert":
            alert_pairs = [
                pair for pair in result.get("associations", [])
                if pair.get("release_id") == spec["release_id"]
                and pair.get("alert_id") == spec["alert_id"]
            ]
            failures = []
            if len(alert_pairs) != spec.get("expected_pair_count", 2):
                failures.append(f"关联对数期望 {spec.get('expected_pair_count', 2)}，实际 {len(alert_pairs)}")
            if any(not pair.get("cross_batch_simultaneous") for pair in alert_pairs):
                failures.append("所有跨批次关联对都应标记 cross_batch_simultaneous=true")
            actual_batches = sorted({pair.get("batch_id") for pair in alert_pairs})
            if actual_batches != spec["batch_ids"]:
                failures.append(f"关联批次期望 {spec['batch_ids']}，实际 {actual_batches}")
            for batch_id, expected_decision in spec.get("expected_decisions", {}).items():
                decision = decisions.get((spec["release_id"], batch_id))
                if not decision or decision.get("decision") != expected_decision:
                    failures.append(
                        f"批次 {batch_id} 裁决期望 {expected_decision}，"
                        f"实际 {(decision or {}).get('decision')}"
                    )
            chain_statuses = [
                (chains.get((spec["release_id"], spec["alert_id"], pair["instance_id"])) or {}).get(
                    "causal_status"
                )
                for pair in alert_pairs
            ]
            if any(status != spec.get("expected_causal_status") for status in chain_statuses):
                failures.append(f"跨批次告警因果状态应全部为 {spec.get('expected_causal_status')}，实际 {chain_statuses}")
            checks.append(
                _check(
                    truth_id, kind, not failures,
                    {
                        "pair_count": spec.get("expected_pair_count", 2),
                        "batch_ids": spec["batch_ids"],
                        "decisions": spec.get("expected_decisions"),
                        "causal_status": spec.get("expected_causal_status"),
                    },
                    {
                        "pair_count": len(alert_pairs),
                        "batch_ids": actual_batches,
                        "cross_flags": [pair.get("cross_batch_simultaneous") for pair in alert_pairs],
                        "decisions": {
                            batch_id: (decisions.get((spec["release_id"], batch_id)) or {}).get("decision")
                            for batch_id in spec.get("expected_decisions", {})
                        },
                        "causal_statuses": chain_statuses,
                        "strengths": [pair.get("association_strength") for pair in alert_pairs],
                    },
                    failures,
                )
            )

        elif kind == "clean_all_ready_proceed":
            decision = decisions.get((spec["release_id"], spec["batch_id"]))
            batch_pairs = [
                pair for pair in result.get("associations", [])
                if pair.get("release_id") == spec["release_id"]
                and pair.get("batch_id") == spec["batch_id"]
            ]
            failures = []
            if not decision or decision.get("decision") != spec["expected_decision"]:
                failures.append(
                    f"裁决期望 {spec['expected_decision']}，实际 {(decision or {}).get('decision')}"
                )
            if len(batch_pairs) != spec.get("expected_association_count", 0):
                failures.append("干净批次不应有关联对")
            if decision and decision.get("gate_status") != "passed":
                failures.append(f"门控应 passed，实际 {decision.get('gate_status')}")
            checks.append(
                _check(
                    truth_id, kind, not failures,
                    {"decision": spec["expected_decision"], "association_count": 0, "gate_status": "passed"},
                    {
                        "decision": (decision or {}).get("decision"),
                        "gate_status": (decision or {}).get("gate_status"),
                        "association_count": len(batch_pairs),
                    },
                    failures,
                )
            )

    actual_error_codes = {error.get("code") for error in result.get("load_errors", [])}
    expected_error_codes = set(truth.get("expected_load_error_codes", []))
    missing_errors = sorted(expected_error_codes - actual_error_codes)
    checks.append(
        _check(
            "TRUTH-LOAD-VIOLATIONS",
            "load_validation",
            not missing_errors,
            sorted(expected_error_codes),
            sorted(actual_error_codes),
            [f"缺少装载错误码: {', '.join(missing_errors)}"] if missing_errors else [],
        )
    )

    actual_conflict_codes = {
        code
        for conflict in result.get("batch_attribution", {}).get("conflicts", [])
        for code in conflict.get("codes", [])
    }
    expected_conflict_codes = set(truth.get("expected_attribution_conflict_codes", []))
    missing_conflicts = sorted(expected_conflict_codes - actual_conflict_codes)
    checks.append(
        _check(
            "TRUTH-ATTRIBUTION-CONFLICTS",
            "attribution_conflict",
            not missing_conflicts,
            sorted(expected_conflict_codes),
            sorted(actual_conflict_codes),
            [f"缺少归属冲突码: {', '.join(missing_conflicts)}"] if missing_conflicts else [],
        )
    )

    expected_diff = truth.get("expected_first_consistency_difference")
    if expected_diff:
        diff = result.get("consistency", {}).get("first_gate_failure_alert_difference") or result.get(
            "consistency", {}
        ).get("first_difference")
        failures = []
        if not diff:
            failures.append("未输出首个一致性差异")
        else:
            if diff.get("batch_seq") != expected_diff["batch_seq"]:
                failures.append(f"首个差异序号期望 {expected_diff['batch_seq']}，实际 {diff.get('batch_seq')}")
            if diff.get("batch_id") != expected_diff["batch_id"]:
                failures.append(f"首个差异批次期望 {expected_diff['batch_id']}，实际 {diff.get('batch_id')}")
            sources = set(diff.get("difference_sources", []))
            for source in expected_diff.get("difference_sources", []):
                if source not in sources:
                    failures.append(f"差异来源缺少 {source}；实际 {sorted(sources)}")
            if expected_diff.get("gate_failure_alert_difference") and not diff.get(
                "involves_gate_failure_alert"
            ):
                failures.append("首个差异应标记为门控失败告警关联差异")
        checks.append(
            _check(
                "TRUTH-FIRST-CONSISTENCY-DIFFERENCE",
                "consistency",
                not failures,
                expected_diff,
                {
                    "batch_seq": (diff or {}).get("batch_seq"),
                    "batch_id": (diff or {}).get("batch_id"),
                    "difference_sources": (diff or {}).get("difference_sources"),
                    "involves_gate_failure_alert": (diff or {}).get(
                        "involves_gate_failure_alert"
                    ),
                    "summary": result.get("consistency", {}).get("summary"),
                },
                failures,
            )
        )

    passed = all(check["passed"] for check in checks)
    return {
        "schema": "dns-rollout-truth-check/1",
        "passed": passed,
        "total_checks": len(checks),
        "passed_checks": sum(1 for check in checks if check["passed"]),
        "checks": checks,
    }
