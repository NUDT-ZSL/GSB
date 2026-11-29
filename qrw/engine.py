"""Fixed-priority, post-order rewrite driver with cycle and budget controls."""

from __future__ import annotations

import time
from dataclasses import dataclass

from .expr import expr_to_dict
from .plan import plan_signature, postorder, render_plan
from .rules import default_rules


@dataclass
class RewriteBudget:
    max_applications: int = 80
    max_signatures: int = 240
    max_seconds: float = 3.0


class RewriteEngine:
    def __init__(self, rules=None, budget=None):
        self.rules = sorted(rules or default_rules(), key=lambda rule: rule.priority)
        self.budget = budget or RewriteBudget()

    def rewrite(self, plan):
        current = plan.clone()
        initial_signature = plan_signature(current)
        signatures = {initial_signature: 0}
        history = [
            {
                "seq": 0,
                "rule": "<initial>",
                "path": "0",
                "signature": initial_signature,
            }
        ]
        traces = []
        rejected_keys = set()
        applications = 0
        rejected = 0
        termination = "fixed_point"
        termination_detail = {}
        started = time.perf_counter()
        deadline = started + float(self.budget.max_seconds)

        while True:
            changed = False
            for rule in self.rules:
                snapshot = list(postorder(current))
                for path, _snapshot_node in snapshot:
                    node = _node_at(current, path)
                    if node is None:
                        continue
                    if time.perf_counter() > deadline:
                        termination = "budget_exhausted"
                        termination_detail = {
                            "reason": "time",
                            "limit_seconds": self.budget.max_seconds,
                            "elapsed_seconds": round(time.perf_counter() - started, 6),
                        }
                        traces.append(
                            {
                                "seq": len(traces) + 1,
                                "status": "budget_exhausted",
                                "rule": rule.name,
                                "path": path,
                                "reason": termination_detail,
                            }
                        )
                        return self._result(
                            current,
                            initial_signature,
                            traces,
                            history,
                            signatures,
                            termination,
                            termination_detail,
                            applications,
                            rejected,
                            started,
                        )
                    proposal = rule.propose(current, path, node)
                    if proposal is None:
                        continue
                    candidate_signature = plan_signature(proposal.root)
                    check_payload = [
                        {
                            "condition": check.name,
                            "passed": check.passed,
                            "detail": check.detail,
                        }
                        for check in proposal.checks
                    ]
                    if not proposal.passed:
                        rejection_key = "|".join(
                            [
                                proposal.rule_name,
                                proposal.path,
                                plan_signature(current),
                                candidate_signature,
                            ]
                        )
                        if rejection_key in rejected_keys:
                            continue
                        rejected_keys.add(rejection_key)
                        rejected += 1
                        traces.append(
                            {
                                "seq": len(traces) + 1,
                                "status": "rejected",
                                "rule": proposal.rule_name,
                                "priority": proposal.priority,
                                "path": proposal.path,
                                "before_signature": plan_signature(current),
                                "candidate_signature": candidate_signature,
                                "checks": check_payload,
                                "violations": proposal.violations,
                                "rollback": True,
                                "details": proposal.details,
                                "before_subtree": proposal.before_subtree,
                                "candidate_subtree": proposal.after_subtree,
                            }
                        )
                        continue

                    if time.perf_counter() > deadline:
                        termination = "budget_exhausted"
                        termination_detail = {
                            "reason": "time",
                            "limit_seconds": self.budget.max_seconds,
                            "elapsed_seconds": round(time.perf_counter() - started, 6),
                        }
                        traces.append(
                            {
                                "seq": len(traces) + 1,
                                "status": "budget_exhausted",
                                "rule": proposal.rule_name,
                                "path": proposal.path,
                                "reason": termination_detail,
                            }
                        )
                        return self._result(
                            current,
                            initial_signature,
                            traces,
                            history,
                            signatures,
                            termination,
                            termination_detail,
                            applications,
                            rejected,
                            started,
                        )

                    if candidate_signature in signatures:
                        first_index = signatures[candidate_signature]
                        cycle_entries = history[first_index:]
                        cycle_path = [
                            {
                                "seq": entry["seq"],
                                "rule": entry["rule"],
                                "path": entry["path"],
                                "signature": entry["signature"],
                            }
                            for entry in cycle_entries
                        ]
                        cycle_path.append(
                            {
                                "seq": len(traces) + 1,
                                "rule": proposal.rule_name,
                                "path": proposal.path,
                                "signature": candidate_signature,
                            }
                        )
                        pairs = []
                        for index in range(len(cycle_path) - 1):
                            pair = [cycle_path[index]["rule"], cycle_path[index + 1]["rule"]]
                            if pair not in pairs:
                                pairs.append(pair)
                        termination = "cycle"
                        termination_detail = {
                            "reason": "signature_revisited",
                            "signature": candidate_signature,
                            "first_seen_sequence": cycle_entries[0]["seq"],
                            "cycle_path": cycle_path,
                            "conflicting_rule_pairs": pairs,
                        }
                        traces.append(
                            {
                                "seq": len(traces) + 1,
                                "status": "cycle_detected",
                                "rule": proposal.rule_name,
                                "priority": proposal.priority,
                                "path": proposal.path,
                                "before_signature": plan_signature(current),
                                "candidate_signature": candidate_signature,
                                "rollback": True,
                                "checks": check_payload,
                                "details": proposal.details,
                                "before_subtree": proposal.before_subtree,
                                "candidate_subtree": proposal.after_subtree,
                            }
                        )
                        return self._result(
                            current,
                            initial_signature,
                            traces,
                            history,
                            signatures,
                            termination,
                            termination_detail,
                            applications,
                            rejected,
                            started,
                        )

                    if applications + 1 > self.budget.max_applications:
                        termination = "budget_exhausted"
                        termination_detail = {
                            "reason": "application_count",
                            "limit": self.budget.max_applications,
                            "attempted": applications + 1,
                        }
                        traces.append(
                            {
                                "seq": len(traces) + 1,
                                "status": "budget_exhausted",
                                "rule": proposal.rule_name,
                                "path": proposal.path,
                                "reason": termination_detail,
                            }
                        )
                        return self._result(
                            current,
                            initial_signature,
                            traces,
                            history,
                            signatures,
                            termination,
                            termination_detail,
                            applications,
                            rejected,
                            started,
                        )
                    if len(signatures) + 1 > self.budget.max_signatures:
                        termination = "budget_exhausted"
                        termination_detail = {
                            "reason": "signature_count",
                            "limit": self.budget.max_signatures,
                            "current": len(signatures),
                        }
                        traces.append(
                            {
                                "seq": len(traces) + 1,
                                "status": "budget_exhausted",
                                "rule": proposal.rule_name,
                                "path": proposal.path,
                                "reason": termination_detail,
                            }
                        )
                        return self._result(
                            current,
                            initial_signature,
                            traces,
                            history,
                            signatures,
                            termination,
                            termination_detail,
                            applications,
                            rejected,
                            started,
                        )

                    current = proposal.root
                    applications += 1
                    changed = True
                    history.append(
                        {
                            "seq": len(traces) + 1,
                            "rule": proposal.rule_name,
                            "path": proposal.path,
                            "signature": candidate_signature,
                        }
                    )
                    signatures[candidate_signature] = len(history) - 1
                    traces.append(
                        {
                            "seq": len(traces) + 1,
                            "status": "accepted",
                            "rule": proposal.rule_name,
                            "priority": proposal.priority,
                            "path": proposal.path,
                            "before_signature": history[-2]["signature"],
                            "after_signature": candidate_signature,
                            "checks": check_payload,
                            "details": proposal.details,
                            "before_subtree": proposal.before_subtree,
                            "after_subtree": proposal.after_subtree,
                        }
                    )
                    # A node gets at most one rule in a pass.  The parent can
                    # still be considered later because it has a different path.
                    break
                if changed:
                    # Restart post-order on the newly shaped subtree while
                    # preserving the current pass's rule priority.
                    break
            if not changed:
                break
            if time.perf_counter() > deadline:
                termination = "budget_exhausted"
                termination_detail = {
                    "reason": "time",
                    "limit_seconds": self.budget.max_seconds,
                    "elapsed_seconds": round(time.perf_counter() - started, 6),
                }
                break

        return self._result(
            current,
            initial_signature,
            traces,
            history,
            signatures,
            termination,
            termination_detail,
            applications,
            rejected,
            started,
        )

    def _result(
        self,
        plan,
        initial_signature,
        traces,
        history,
        signatures,
        termination,
        termination_detail,
        applications,
        rejected,
        started,
    ):
        return {
            "plan": plan,
            "plan_text": render_plan(plan),
            "initial_signature": initial_signature,
            "final_signature": plan_signature(plan),
            "traces": traces,
            "history": history,
            "signature_count": len(signatures),
            "termination": termination,
            "termination_detail": termination_detail,
            "applications": applications,
            "rejected": rejected,
            "elapsed_seconds": round(time.perf_counter() - started, 6),
            "converged": termination == "fixed_point",
        }


def _node_at(root, path):
    if path == "0":
        return root
    node = root
    for part in path.split(".")[1:]:
        index = int(part)
        if index >= len(node.children):
            return None
        node = node.children[index]
    return node

