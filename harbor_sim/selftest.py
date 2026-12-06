"""Self-test for the deterministic sample shipped with the project."""

from __future__ import annotations

from .errors import HarborError
from .expectations import verify_expected
from .model import RulesConfig, Scenario


def run_selftest(
    scenario: Scenario,
    rules_a: RulesConfig,
    rules_b: RulesConfig,
) -> dict:
    if scenario.expected is None:
        raise HarborError(
            "E_EXPECTED",
            "scenario does not contain an embedded expected block",
            path="expected",
        )
    result = verify_expected(
        scenario,
        rules_a,
        rules_b,
        scenario.expected,
    )
    result["scenario_id"] = scenario.scenario_id
    result["seed"] = scenario.seed
    result["versions"] = [rules_a.version_id, rules_b.version_id]
    return result
