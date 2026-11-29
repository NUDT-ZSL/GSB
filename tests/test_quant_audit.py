from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from quant_audit.audit import run_audit
from quant_audit.calibration import build_calibration_plans
from quant_audit.generator import generate_dataset, write_dataset
from quant_audit.incremental import compare_result_maps
from quant_audit.normalization import normalize_documents
from quant_audit.verifier import verify_audit


class QuantAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = generate_dataset(20261130, include_events=True)
        (
            cls.normalized,
            cls.normalization_report,
            cls.normalization_diagnostics,
        ) = normalize_documents(cls.dataset["inference_schemas"])
        cls.audit = run_audit(
            cls.dataset,
            cls.normalized,
            cls.normalization_diagnostics,
        )
        cls.verification = verify_audit(
            cls.dataset, cls.normalized, cls.audit
        )

    def test_generation_is_byte_for_byte_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_path = Path(first) / "data"
            second_path = Path(second) / "data"
            write_dataset(
                generate_dataset(20261130, include_events=True), first_path
            )
            write_dataset(
                generate_dataset(20261130, include_events=True), second_path
            )
            first_files = sorted(
                path.relative_to(first_path) for path in first_path.rglob("*.json")
            )
            second_files = sorted(
                path.relative_to(second_path) for path in second_path.rglob("*.json")
            )
            self.assertEqual(first_files, second_files)
            for relative in first_files:
                self.assertEqual(
                    (first_path / relative).read_bytes(),
                    (second_path / relative).read_bytes(),
                    msg=f"nondeterministic file {relative}",
                )

    def test_three_schema_versions_normalize_equivalently(self) -> None:
        self.assertEqual(
            self.normalization_report["valid_source_versions"],
            ["v1", "v2", "v3"],
        )
        self.assertTrue(self.normalization_report["equivalent"])
        self.assertEqual(self.normalization_report["mismatch_count"], 0)
        self.assertGreater(
            self.normalization_report["checked_field_count"], 70
        )
        provenance = self.normalized["field_provenance"]
        self.assertIn("weight_caliber.scale_representation", provenance)
        self.assertEqual(
            {item["source_version"] for item in provenance["weight_caliber.scale_representation"]},
            {"v1", "v2", "v3"},
        )

    def test_end_to_end_verification_passes(self) -> None:
        self.assertTrue(self.verification["passed"], self.verification["failures"])
        self.assertEqual(
            len(self.audit["request_results"]), len(self.dataset["requests"])
        )
        self.assertTrue(self.audit["incremental_report"]["consistent"])
        self.assertEqual(
            len(self.audit["attributions"]),
            len(self.audit["failed_requests"]),
        )
        self.assertGreater(len(self.audit["failed_requests"]), 0)
        self.assertGreater(len(self.audit["skipped_requests"]), 0)

    def test_calibration_anomalies_are_scoped_and_clearly_diagnosed(self) -> None:
        plans, invalid, diagnostics = build_calibration_plans(
            self.dataset["calibration_sets"], self.normalized["model"]
        )
        self.assertNotIn("CAL-PL06-C1-V1", plans)
        self.assertEqual(
            invalid["CAL-PL06-C1-V1"]["code"],
            "MISSING_CALIBRATION_SAMPLES",
        )
        self.assertNotIn("CAL-PL08-C1-V1", plans)
        self.assertEqual(
            invalid["CAL-PL08-C1-V1"]["code"], "ZERO_SCALE"
        )
        codes = {item["code"] for item in diagnostics}
        self.assertIn("MISSING_CALIBRATION_SAMPLES", codes)
        self.assertIn("ZERO_SCALE", codes)
        skipped_by_section = {
            item["section_id"]
            for item in self.audit["skipped_requests"]
        }
        self.assertTrue({"PL-06", "PL-07", "PL-08"}.issubset(skipped_by_section))
        self.assertGreater(
            sum(
                1
                for item in self.audit["request_results"]
                if item["status"] == "ok"
            ),
            0,
        )

    def test_unit_conflict_skips_only_conflicting_schema(self) -> None:
        schemas = copy.deepcopy(self.dataset["inference_schemas"])
        schemas["v1"]["output"]["unit"] = "kPa"
        normalized, report, diagnostics = normalize_documents(schemas)
        self.assertEqual(report["valid_source_versions"], ["v2", "v3"])
        self.assertEqual(report["selected_primary_version"], "v2")
        self.assertTrue(report["equivalent"])
        self.assertIn(
            "UNIT_CONFLICT",
            {
                item["code"]
                for item in diagnostics
                if item.get("source_version") == "v1"
            },
        )
        self.assertEqual(normalized["model"]["output"]["unit"], "MPa")

    def test_calibration_feature_unit_conflict_invalidates_that_set(self) -> None:
        calibration_sets = copy.deepcopy(self.dataset["calibration_sets"])
        target = next(
            item
            for item in calibration_sets
            if item["calibration_set_id"] == "CAL-PL01-GASA-V1"
        )
        target["feature_unit"] = "bar"
        plans, invalid, diagnostics = build_calibration_plans(
            calibration_sets, self.normalized["model"]
        )
        self.assertNotIn("CAL-PL01-GASA-V1", plans)
        self.assertEqual(invalid["CAL-PL01-GASA-V1"]["code"], "UNIT_CONFLICT")
        self.assertIn(
            "UNIT_CONFLICT", {item["code"] for item in diagnostics}
        )

    def test_no_event_incremental_matches_full(self) -> None:
        dataset = generate_dataset(20261130, include_events=False)
        normalized, _, diagnostics = normalize_documents(
            dataset["inference_schemas"]
        )
        audit = run_audit(dataset, normalized, diagnostics)
        verification = verify_audit(dataset, normalized, audit)
        self.assertTrue(verification["passed"], verification["failures"])
        self.assertEqual(audit["incremental_report"]["event_count"], 0)
        self.assertEqual(
            audit["incremental_report"]["incremental_recomputed_request_count"],
            0,
        )
        self.assertTrue(audit["incremental_report"]["consistent"])
        self.assertIsNone(audit["incremental_report"]["first_mismatch"])

    def test_first_mismatch_reports_request_id_and_cause(self) -> None:
        incremental = {
            "REQ-0001": {"status": "ok", "output_deviation": 0.01},
            "REQ-0002": {"status": "ok", "output_deviation": 0.02},
        }
        full = {
            "REQ-0001": {"status": "ok", "output_deviation": 0.01},
            "REQ-0002": {"status": "ok", "output_deviation": 0.03},
        }
        comparison = compare_result_maps(
            incremental, full, ["REQ-0001", "REQ-0002"]
        )
        self.assertFalse(comparison["consistent"])
        self.assertEqual(
            comparison["first_mismatch"]["request_id"], "REQ-0002"
        )
        self.assertIn("output_deviation", comparison["first_mismatch"]["cause"])


if __name__ == "__main__":
    unittest.main()

