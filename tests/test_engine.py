from __future__ import annotations

import unittest

from adjudicator.engine import adjudicate
from adjudicator.verification import verify_reference
from tests.helpers import parsed, registration, renewal, ts


def checkpoint_at(result, logical_time):
    return next(item for item in result["checkpoints"] if item["logical_time"] == logical_time)


class LeaseStateTests(unittest.TestCase):
    def test_valid_expiring_expired_without_system_clock(self) -> None:
        result = adjudicate(
            parsed([registration("i-1", "org-a", version=1, lease=600, grace=100)])
        )
        trajectory = result["leases"]["i-1"]["state_trajectory"]
        self.assertEqual(
            [(item["at"], item["lease_state"]) for item in trajectory],
            [(ts(0), "valid"), (ts(500), "expiring"), (ts(600), "expired")],
        )
        self.assertEqual(checkpoint_at(result, ts(500))["instances"]["i-1"]["lease_state"], "expiring")
        self.assertEqual(checkpoint_at(result, ts(600))["instances"]["i-1"]["lease_state"], "expired")

    def test_successful_renewal_extends_and_late_success_is_rejected(self) -> None:
        result = adjudicate(
            parsed(
                [registration("i-1", "org-a", version=1, lease=500, grace=100)],
                [
                    renewal("i-1", 1, ts(400), "success"),
                    renewal("i-1", 2, ts(1000), "success"),
                ],
            )
        )
        checks = result["leases"]["i-1"]["renewals"]
        self.assertTrue(checks[0]["accepted"])
        self.assertEqual(checks[0]["expires_before"], ts(500))
        self.assertEqual(checks[0]["expires_after"], ts(1000))
        self.assertFalse(checks[1]["accepted"])
        self.assertEqual(checks[1]["effect"], "rejected_after_expiry")
        self.assertEqual(result["leases"]["i-1"]["final_lease_state"], "expired")

    def test_failure_does_not_extend(self) -> None:
        result = adjudicate(
            parsed(
                [registration("i-1", "org-a", version=1, lease=400, grace=50)],
                [renewal("i-1", 1, ts(300), "failure")],
            )
        )
        check = result["leases"]["i-1"]["renewals"][0]
        self.assertFalse(check["accepted"])
        self.assertEqual(check["effect"], "failure_no_extension")
        self.assertEqual(check["expires_after"], ts(400))

    def test_same_timestamp_event_sequence_is_stable(self) -> None:
        result = adjudicate(
            parsed(
                [registration("i-1", "org-a", version=1)],
                [
                    renewal("i-1", 8, ts(200), "failure"),
                    renewal("i-1", 1, ts(200), "success"),
                ],
            )
        )
        self.assertEqual(checkpoint_at(result, ts(200))["event_seqs"], [1, 8])
        self.assertEqual(
            [item["event_seq"] for item in result["leases"]["i-1"]["renewals"]],
            [1, 8],
        )


class DirectoryTests(unittest.TestCase):
    def test_higher_version_wins_even_with_narrower_coverage(self) -> None:
        result = adjudicate(
            parsed(
                [
                    registration(
                        "wide-v1",
                        "org-a",
                        version=1,
                        start="1900-01-01",
                        end="2025-12-31",
                    ),
                    registration(
                        "narrow-v2",
                        "org-a",
                        version=2,
                        start="2000-01-01",
                        end="2010-12-31",
                        registered_at=ts(10),
                    ),
                ]
            )
        )
        final = result["snapshots"][-1]["directory"]["org-a"]
        self.assertEqual(final["source_instance_id"], "narrow-v2")
        lagging = next(
            item
            for checkpoint in result["checkpoints"]
            for item in checkpoint["instances"].values()
            if item["version_lagging"]
        )
        self.assertEqual(lagging["exclusion_reason"], "version_lagging")

    def test_same_version_wider_then_earlier_start_wins(self) -> None:
        result = adjudicate(
            parsed(
                [
                    registration(
                        "wide-early", "org-a", version=2, start="1900-01-01", end="2025-12-31"
                    ),
                    registration(
                        "narrow-late", "org-a", version=2, start="2005-01-01", end="2018-12-31"
                    ),
                ]
            )
        )
        directory = result["snapshots"][0]["directory"]["org-a"]
        self.assertEqual(directory["source_instance_id"], "wide-early")
        self.assertEqual(
            directory["routing_basis"]["active_candidates"][0]["instance_id"],
            "wide-early",
        )

    def test_fallback_to_last_visible_and_unavailable_when_never_visible(self) -> None:
        result = adjudicate(
            parsed(
                [
                    registration(
                        "visible",
                        "org-a",
                        version=1,
                        lease=100,
                        grace=20,
                    ),
                    {
                        **registration("invalid", "org-b", version=1),
                        "version": None,
                    },
                ]
            )
        )
        fallback = result["snapshots"][-1]["directory"]["org-a"]
        self.assertEqual(fallback["route_kind"], "fallback")
        self.assertEqual(fallback["fallback"]["source_instance_id"], "visible")
        self.assertEqual(fallback["fallback"]["judged_at"], ts(100))
        never = result["snapshots"][-1]["directory"]["org-b"]
        self.assertFalse(never["available"])
        self.assertEqual(never["route_kind"], "unavailable")
        self.assertIn("no_visible_version_ever", never["routing_basis"]["rule"])

    def test_reference_calculator_matches_every_test_scenario(self) -> None:
        parsed_input = parsed(
            [
                registration("i-1", "org-a", version=1, lease=600, grace=100),
                registration(
                    "i-2",
                    "org-a",
                    version=2,
                    lease=400,
                    grace=80,
                    registered_at=ts(200),
                ),
                registration("i-3", "org-b", version=1, lease=300, grace=50),
            ],
            [
                renewal("i-1", 1, ts(300), "success"),
                renewal("i-3", 2, ts(250), "failure"),
                renewal("i-3", 3, ts(100), "success"),
            ],
        )
        result = adjudicate(parsed_input)
        verification = verify_reference(parsed_input, main_result=result)
        self.assertTrue(verification["ok"], verification["differences"])

    def test_verification_reports_precise_location_on_divergence(self) -> None:
        parsed_input = parsed([registration("i-1", "org-a", version=1, lease=100, grace=20)])
        result = adjudicate(parsed_input)
        result["checkpoints"][0]["directory"]["org-a"]["source_instance_id"] = "wrong-id"
        verification = verify_reference(parsed_input, main_result=result)
        self.assertFalse(verification["ok"])
        self.assertTrue(any(item["org_id"] == "org-a" for item in verification["differences"]))
        self.assertTrue(any(item["instance_id"] == "i-1" for item in verification["differences"]))
        self.assertTrue(all(item["logical_time"] for item in verification["differences"]))


if __name__ == "__main__":
    unittest.main()
