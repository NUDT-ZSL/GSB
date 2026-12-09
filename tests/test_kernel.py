from __future__ import annotations

import json
import time
import unittest

from gage_diag.kernel import diagnose_payload
from gage_diag.reference import reference_diagnose
from gage_diag.simulation import (
    BASELINE_DESIGN,
    LARGE_DESIGN,
    boundary_cases,
    generate_case,
)


class KernelAcceptanceTests(unittest.TestCase):
    def test_estimate_matches_independent_reference(self) -> None:
        for design in (BASELINE_DESIGN, LARGE_DESIGN):
            for scheme in ("operator", "part", "cross"):
                for offset in ("none", "grouping", "weight", "resampling"):
                    payload = generate_case(
                        design,
                        scheme,
                        offset,
                        repeat_index=0,
                        include_baseline=(offset != "none"),
                    )
                    result = diagnose_payload(payload)
                    reference = reference_diagnose(
                        payload["records"],
                        payload["config"],
                        payload["truth"],
                        payload["batch_id"],
                    )
                    self.assertEqual(result["status"], "ok")
                    self.assertLessEqual(
                        abs(result["estimate"] - reference["reference_estimate"]),
                        0.01,
                    )

    def test_three_offset_types_are_classified(self) -> None:
        for scheme in ("operator", "part", "cross"):
            for offset in ("grouping", "weight", "resampling"):
                payload = generate_case(
                    BASELINE_DESIGN, scheme, offset, repeat_index=3
                )
                result = diagnose_payload(payload)
                self.assertEqual(result["offset"]["type"], offset)
                self.assertEqual(result["decision"], "retest")
                self.assertTrue(result["offset"]["affected_strata"])
                self.assertTrue(result["offset"]["remediation"])

    def test_grouping_evidence_localizes_exact_cells(self) -> None:
        payload = generate_case(
            BASELINE_DESIGN, "cross", "grouping", repeat_index=4
        )
        result = diagnose_payload(payload)
        expected = {
            (payload["injection"]["operator"], part)
            for part in payload["injection"]["parts"]
        }
        actual = {
            (cell["operator"], cell["part"])
            for cell in result["offset"]["affected_cells"]
        }
        self.assertEqual(actual, expected)
        self.assertEqual(
            result["offset"]["affected_operators"],
            [payload["injection"]["operator"]],
        )

    def test_boundary_inputs_are_fast_rejections(self) -> None:
        for name, payload in boundary_cases().items():
            started = time.perf_counter()
            result = diagnose_payload(payload)
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 5.0)
            self.assertEqual(result["status"], "rejected")
            self.assertIsNone(result["estimate"])
            self.assertIsNone(result["ci"])
            self.assertTrue(result["low_confidence"])
            self.assertIn("reject", result["decision"])

    def test_same_config_is_bit_stable(self) -> None:
        payload = generate_case(
            BASELINE_DESIGN, "operator", "grouping", repeat_index=7
        )
        runs = [diagnose_payload(payload) for _ in range(3)]
        compared = [
            {
                "estimate": run["estimate"],
                "ci": run["ci"],
                "decision": run["decision"],
                "offset": run["offset"],
                "evidence": run["evidence"],
            }
            for run in runs
        ]
        serialized = [json.dumps(item, sort_keys=True) for item in compared]
        self.assertEqual(serialized[0], serialized[1])
        self.assertEqual(serialized[1], serialized[2])

    def test_conventions_do_not_move_published_result(self) -> None:
        payload = generate_case(
            BASELINE_DESIGN, "cross", "none", repeat_index=13, include_baseline=False
        )
        base_result = diagnose_payload(payload)
        variants = []
        for scheme in ("operator", "part", "cross"):
            config = dict(payload["config"])
            config["grouping_scheme"] = scheme
            variants.append(
                diagnose_payload(
                    {
                        "batch_id": payload["batch_id"],
                        "records": payload["records"],
                        "config": config,
                    }
                )
            )
        scaled = [dict(record) for record in payload["records"]]
        for record in scaled:
            record["weight"] = float(record["weight"]) * 1.37
        variants.append(
            diagnose_payload(
                {
                    "batch_id": payload["batch_id"],
                    "records": scaled,
                    "config": payload["config"],
                }
            )
        )
        config = dict(payload["config"])
        config["resample_scheme"] = "flat"
        variants.append(
            diagnose_payload(
                {
                    "batch_id": payload["batch_id"],
                    "records": payload["records"],
                    "config": config,
                }
            )
        )
        for variant in variants:
            self.assertLessEqual(
                abs(variant["estimate"] - base_result["estimate"]), 1e-12
            )
            self.assertLessEqual(
                abs(variant["ci"]["low"] - base_result["ci"]["low"]), 1e-12
            )
            self.assertLessEqual(
                abs(variant["ci"]["high"] - base_result["ci"]["high"]), 1e-12
            )

    def test_truth_metadata_is_not_consumed_by_kernel(self) -> None:
        payload = generate_case(
            BASELINE_DESIGN, "cross", "grouping", repeat_index=5
        )
        with_truth = diagnose_payload(payload)
        stripped = {
            "batch_id": payload["batch_id"],
            "records": payload["records"],
            "config": payload["config"],
            "baseline": payload.get("baseline"),
        }
        without_truth = diagnose_payload(stripped)
        self.assertEqual(
            json.dumps(
                {
                    "estimate": with_truth["estimate"],
                    "ci": with_truth["ci"],
                    "decision": with_truth["decision"],
                    "offset": with_truth["offset"],
                },
                sort_keys=True,
            ),
            json.dumps(
                {
                    "estimate": without_truth["estimate"],
                    "ci": without_truth["ci"],
                    "decision": without_truth["decision"],
                    "offset": without_truth["offset"],
                },
                sort_keys=True,
            ),
        )


if __name__ == "__main__":
    unittest.main()
