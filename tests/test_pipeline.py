from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from molscreen.errors import BusinessError
from molscreen.features import CORE_FEATURES, FeatureEngine, FeatureResult
from molscreen.io_utils import read_dataset
from molscreen.normalization import StructureNormalizer
from molscreen.pipeline import run_screen
from molscreen.screening import prepare_dataset
from molscreen.validation import run_validation


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


class NormalizationTests(unittest.TestCase):
    def test_salt_aromatic_and_tautomer_normalisation(self) -> None:
        normalizer = StructureNormalizer()
        salt = normalizer.normalize("CC(=O)[O-].[Na+]", 1, "salt")
        acid = normalizer.normalize("CC(=O)O", 2, "acid")
        kekule = normalizer.normalize("C1=CC=CC=C1", 3, "kekule")
        aromatic = normalizer.normalize("c1ccccc1", 4, "aromatic")
        enol = normalizer.normalize("CC(O)=CC(=O)C", 5, "enol")
        diketone = normalizer.normalize("CC(=O)CC(=O)C", 6, "diketone")

        self.assertTrue(salt.ok)
        self.assertEqual(salt.normalized_smiles, acid.normalized_smiles)
        self.assertEqual(kekule.normalized_smiles, aromatic.normalized_smiles)
        self.assertEqual(enol.normalized_smiles, diketone.normalized_smiles)
        self.assertEqual(salt.steps["fragments_removed"], 1)


class FeatureTests(unittest.TestCase):
    def test_required_descriptors_and_graph_bits_are_finite(self) -> None:
        engine = FeatureEngine()
        result = engine.compute("c1ccccc1C(=O)O", "x", 1)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.values), len(engine.feature_names))
        for feature in CORE_FEATURES:
            self.assertIn(feature, result.values)
        self.assertEqual(sum(name.startswith("graph_morgan_") for name in result.values), 64)

    def test_nonfinite_feature_is_rejected(self) -> None:
        class BrokenEngine(FeatureEngine):
            def compute(
                self,
                normalized_smiles: str,
                record_id: str,
                source_index: int,
                min_mw: float = 10.0,
                max_mw: float = 2000.0,
            ) -> FeatureResult:
                return FeatureResult(
                    record_id=record_id,
                    source_index=source_index,
                    normalized_smiles=normalized_smiles,
                    values={name: float("nan") for name in self.feature_names},
                    missing_features=list(self.feature_names),
                    error_codes=["E_NONFINITE_FEATURE"],
                    is_valid=False,
                )

        dataset = read_dataset(DATA / "candidate_library.csv", "candidates")
        prepared = prepare_dataset(
            dataset,
            StructureNormalizer(),
            BrokenEngine(),
            min_mw=10.0,
            max_mw=2000.0,
        )
        self.assertTrue(
            all(
                "E_NONFINITE_FEATURE"
                in (item.features.error_codes if item.features else [])
                for item in prepared.records
                if item.normalization.ok
            )
        )


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.output = Path(cls.temp.name) / "screen"
        cls.result = run_screen(
            DATA / "candidate_library.csv",
            DATA / "labeled_set.csv",
            cls.output,
            threshold=5.5,
            top_k=8,
            target_name="activity_pIC50",
        )
        cls.report = cls.result["report"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_reports_and_required_fields(self) -> None:
        report = json.loads((self.output / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "success")
        self.assertEqual(len(report["data_fingerprint"]), 64)
        required = {
            "normalization",
            "feature_schema",
            "model",
            "model_evaluation",
            "candidate_predictions",
            "ranking",
            "errors",
            "warnings",
            "recommendations",
        }
        self.assertTrue(required.issubset(report))
        self.assertTrue((self.output / "report.txt").exists())
        self.assertTrue((self.output / "model.json").exists())
        self.assertTrue((self.output / "features.csv").exists())
        self.assertTrue((self.output / "normalization_log.csv").exists())

    def test_metrics_and_error_log(self) -> None:
        self.assertLess(self.report["model_evaluation"]["holdout"]["rmse"], 0.5)
        self.assertGreater(self.report["model_evaluation"]["holdout"]["r2"], 0.5)
        error_codes = {item["error_code"] for item in self.report["errors"]}
        self.assertIn("E_INVALID_SMILES", error_codes)
        self.assertIn("E_EMPTY_SMILES", error_codes)
        self.assertIn("E_MOLECULAR_WEIGHT_OUT_OF_RANGE", error_codes)
        self.assertGreater(self.report["ranking"]["selected_count"], 0)

    def test_duplicate_is_not_selected_twice(self) -> None:
        selected = self.report["ranking"]["selected_ids"]
        group = next(
            group
            for group in self.report["normalization"]["candidate_duplicate_groups"]
            if "C903_kekule_benzene" in group["record_ids"]
        )
        self.assertLessEqual(
            len(set(selected) & set(group["record_ids"])),
            1,
        )
        reasons = {row["record_id"]: row for row in self.report["ranking"]["items"]}
        duplicate_id = next(
            record_id
            for record_id in group["record_ids"]
            if reasons[record_id]["decision_code"] == "DUPLICATE_CANONICAL"
        )
        self.assertNotIn(duplicate_id, selected)

    def test_validation_is_independent_and_deterministic(self) -> None:
        first = run_validation(
            self.result["model_path"],
            DATA / "validation_library.csv",
            Path(self.temp.name) / "validation_a",
            top_k=6,
            activity_threshold=6.0,
        )
        second = run_validation(
            self.result["model_path"],
            DATA / "validation_library.csv",
            Path(self.temp.name) / "validation_b",
            top_k=6,
            activity_threshold=6.0,
        )
        self.assertFalse(first["reproducibility"]["random_seed_used_for_validation"])
        self.assertTrue(first["reproducibility"]["deterministic_predictions"])
        self.assertLess(first["metrics"]["rmse"], 0.5)
        self.assertGreaterEqual(first["ranking_evaluation"]["ranking_hit_rate"], 0.66)
        first_csv = (Path(self.temp.name) / "validation_a" / "predictions.csv").read_bytes()
        second_csv = (Path(self.temp.name) / "validation_b" / "predictions.csv").read_bytes()
        self.assertEqual(first_csv, second_csv)

    def test_data_fingerprint_is_stable_across_retrain(self) -> None:
        second = run_screen(
            DATA / "candidate_library.csv",
            DATA / "labeled_set.csv",
            Path(self.temp.name) / "screen_repeat",
            threshold=5.5,
            top_k=8,
            target_name="activity_pIC50",
        )
        self.assertEqual(
            self.report["data_fingerprint"], second["report"]["data_fingerprint"]
        )


class ErrorHandlingTests(unittest.TestCase):
    def test_empty_candidate_file_has_business_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            empty = Path(temp) / "candidates.csv"
            empty.write_text("", encoding="utf-8")
            with self.assertRaises(BusinessError) as caught:
                run_screen(empty, DATA / "labeled_set.csv", Path(temp) / "out")
            self.assertEqual(caught.exception.code, "E_EMPTY_CANDIDATE_LIBRARY")

    def test_molecular_weight_boundary_has_business_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            candidates = Path(temp) / "candidates.csv"
            candidates.write_text(
                "id,smiles\nH001," + "C" * 220 + "\n", encoding="utf-8"
            )
            with self.assertRaises(BusinessError) as caught:
                run_screen(candidates, DATA / "labeled_set.csv", Path(temp) / "out")
            self.assertEqual(caught.exception.code, "E_MOLECULAR_WEIGHT_OUT_OF_RANGE")

    def test_extreme_binary_imbalance_has_business_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            labels = Path(temp) / "labels.csv"
            with (DATA / "labeled_set.csv").open(encoding="utf-8-sig") as source_handle:
                source = list(csv.DictReader(source_handle))
            with labels.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=["id", "smiles", "activity", "split"]
                )
                writer.writeheader()
                for index, row in enumerate(source[:20]):
                    writer.writerow(
                        {
                            "id": f"B{index + 1:03d}",
                            "smiles": row["smiles"],
                            "activity": 1 if index == 0 else 0,
                            "split": ["train", "validation", "holdout"][index % 3],
                        }
                    )
            with self.assertRaises(BusinessError) as caught:
                run_screen(
                    DATA / "candidate_library.csv",
                    labels,
                    Path(temp) / "out",
                )
            self.assertEqual(caught.exception.code, "E_EXTREME_CLASS_IMBALANCE")


if __name__ == "__main__":
    unittest.main()

