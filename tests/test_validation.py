from __future__ import annotations

import unittest

from port_scheduler.config import normalize_scenario
from port_scheduler.engine import run_scenario


def base_scenario() -> dict:
    return {
        "seed": 1,
        "groups": [
            {
                "name": "g",
                "templateLabels": {"app": "g"},
                "pods": [{"name": "g-0", "labels": {"app": "g"}}],
                "topologySpreadConstraints": [
                    {
                        "maxSkew": 1,
                        "whenUnsatisfiable": "DoNotSchedule",
                        "topologyKey": "zone",
                        "labelSelector": {"matchLabels": {"app": "g"}},
                    }
                ],
            }
        ],
        "nodes": [
            {
                "name": "n0",
                "labels": {"zone": "berth-a"},
                "allocatablePods": 3,
            }
        ],
        "existingPods": [],
        "events": [
            {
                "t": 1,
                "type": "rollout",
                "group": "g",
                "pods": [{"name": "g-1", "labels": {"app": "g"}}],
            }
        ],
    }


class ValidationTests(unittest.TestCase):
    def test_invalid_max_skew_has_path_and_prevents_binding(self) -> None:
        scenario = base_scenario()
        scenario["groups"][0]["topologySpreadConstraints"][0]["maxSkew"] = -1
        spec = normalize_scenario(scenario)
        self.assertFalse(spec.valid)
        self.assertEqual(spec.groups[0].valid, False)
        self.assertEqual(
            spec.errors[0]["path"],
            "groups[0].topologySpreadConstraints[0].maxSkew",
        )
        result = run_scenario(scenario)
        self.assertEqual(result["decisions"][0]["status"], "invalid_constraint")
        self.assertIsNone(result["decisions"][0]["node"])
        self.assertEqual(result["summary"]["scheduledBindings"], [])

    def test_invalid_when_unsatisfiable(self) -> None:
        scenario = base_scenario()
        scenario["groups"][0]["topologySpreadConstraints"][0][
            "whenUnsatisfiable"
        ] = "Ignore"
        spec = normalize_scenario(scenario)
        self.assertFalse(spec.valid)
        self.assertEqual(
            spec.errors[0]["path"],
            "groups[0].topologySpreadConstraints[0].whenUnsatisfiable",
        )

    def test_bool_is_not_accepted_as_integer(self) -> None:
        scenario = base_scenario()
        scenario["groups"][0]["topologySpreadConstraints"][0]["maxSkew"] = True
        spec = normalize_scenario(scenario)
        self.assertFalse(spec.valid)
        self.assertEqual(spec.errors[0]["code"], "invalid_value")

    def test_missing_label_selector_reports_field_path(self) -> None:
        scenario = base_scenario()
        del scenario["groups"][0]["topologySpreadConstraints"][0]["labelSelector"]
        spec = normalize_scenario(scenario)
        self.assertFalse(spec.valid)
        self.assertEqual(
            spec.errors[0]["path"],
            "groups[0].topologySpreadConstraints[0].labelSelector",
        )

    def test_normalized_members_use_label_selector(self) -> None:
        scenario = base_scenario()
        scenario["groups"][0]["pods"].append(
            {"name": "not-a-member", "labels": {"app": "other"}}
        )
        result = run_scenario(scenario)
        normalized = result["normalized"]["groups"][0]
        constraint = normalized["constraints"][0]
        self.assertEqual(constraint["memberNames"], ["g-0", "g-1"])
        self.assertNotIn("not-a-member", normalized["memberNames"])


if __name__ == "__main__":
    unittest.main()
