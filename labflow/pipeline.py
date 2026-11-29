"""端到端推演编排。"""

from __future__ import annotations

from .actions import build_action_plan
from .attribution import attribute_backlogs, detect_degradation
from .backup import assign_takeover, build_takeover_report
from .conservation import check_conservation
from .engine import simulate
from .gaps import build_gap_report
from .model import Policy, Scenario
from .retransmit import settle_retransmission


def run_pipeline(scenario: Scenario, policy: Policy):
    assignment = assign_takeover(scenario, policy)
    sim_result = simulate(scenario, policy, assignment)
    degradation = detect_degradation(scenario, policy)
    attribution = attribute_backlogs(scenario, policy, sim_result)
    gap_report = build_gap_report(scenario, sim_result, assignment)
    takeover_report = build_takeover_report(scenario, policy, assignment, sim_result)
    retransmit_report = settle_retransmission(scenario, policy, sim_result,
                                              gap_report, assignment)
    action_plan = build_action_plan(scenario, policy, gap_report,
                                    takeover_report, retransmit_report)
    conservation = check_conservation(scenario, sim_result)

    return {
        "policy": _policy_dict(policy),
        "assignment": assignment,
        "simulation": sim_result,
        "degradation_intervals": degradation,
        "attribution": attribution,
        "gap_report": gap_report,
        "takeover_report": takeover_report,
        "retransmit_report": retransmit_report,
        "action_plan": action_plan,
        "conservation": conservation,
    }


def _policy_dict(policy: Policy):
    return {
        "switch_window": policy.switch_window,
        "retransmit_window": policy.retransmit_window,
        "surge_ratio": policy.surge_ratio,
        "health_floor": policy.health_floor,
        "health_window": policy.health_window,
        "baseline_window": policy.baseline_window,
        "overrides": policy.overrides,
        "tweaks": [dict(item) for item in policy.tweaks],
    }

