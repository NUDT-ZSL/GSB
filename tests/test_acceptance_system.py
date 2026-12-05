import tempfile
import unittest
from pathlib import Path

from migration_audit.cli import run_adjudication
from migration_audit.generator import generate_all
from migration_audit.reference import run_reference
from migration_audit.verification import verify_all


class AcceptanceSystemTest(unittest.TestCase):
    def test_generation_adjudication_reference_and_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            storage = Path(temporary) / "storage"
            manifest = generate_all(storage)
            self.assertEqual(manifest["file_count"], 21)

            report = run_adjudication(storage)
            self.assertEqual(report["summary"]["case_count"], 14)
            self.assertEqual(report["summary"]["error_count"], 4)
            self.assertIn("E_COL_UNDEFINED", report["summary"]["error_codes"])
            self.assertIn("E_PARAM_NORMALIZE", report["summary"]["error_codes"])

            reference = run_reference(storage)
            self.assertEqual(len(reference["cases"]), 14)

            verification = verify_all(
                storage,
                main_report=report,
                reference_report=reference,
                check_determinism=True,
            )
            self.assertTrue(verification["ok"], verification["mismatches"])
            self.assertEqual(verification["mismatch_count"], 0)

            error_cases = {
                case["case_id"]: case for case in report["cases"] if case["status"] == "ERROR"
            }
            self.assertEqual(
                error_cases["CASE_NEW_COL_V1"]["error"]["code"],
                "E_COL_UNDEFINED",
            )
            self.assertEqual(
                error_cases["CASE_NEW_COL_V1"]["error"]["column"],
                "flow_reason_code",
            )
            self.assertEqual(
                error_cases["CASE_ROLLBACK_COL"]["error"]["version"],
                2,
            )
            self.assertEqual(
                error_cases["CASE_PARAM_BAD_PROV"]["error"]["field"],
                "inflow_province",
            )
            self.assertEqual(
                error_cases["CASE_PARAM_BAD_MONTH"]["error"]["field"],
                "stat_month",
            )

            categories = {
                item["reason_category"]
                for comparison in report["comparisons"]
                for item in comparison["attribution_items"]
            }
            self.assertEqual(
                categories,
                {
                    "PARTITION_MERGE_ROW_MIGRATION",
                    "NEW_CODE_CALIBER",
                    "PARAM_NORMALIZATION_DIFF",
                },
            )


if __name__ == "__main__":
    unittest.main()
