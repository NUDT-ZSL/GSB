from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from athlete_analysis.generate import DEFAULT_CONFIG as GENERATOR_DEFAULT_CONFIG
from athlete_analysis.generate import generate_dataframe
from athlete_analysis.compare import compare_runs
from athlete_analysis.pipeline import DEFAULT_CONFIG as PIPELINE_DEFAULT_CONFIG
from athlete_analysis.pipeline import run_pipeline
from athlete_analysis.utils import deep_merge


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir.name)
        generator_config = deep_merge(
            GENERATOR_DEFAULT_CONFIG,
            {
                "n_records": 320,
                "n_athletes": 16,
                "ambiguous_action_rate": 0.07,
                "anomalies": {
                    "quality_label_lowering": 0.04,
                    "missing_numeric": 0.02,
                    "extreme_numeric": 0.02,
                    "unknown_category": 0.01,
                    "non_numeric_text": 0.01,
                },
            },
        )
        cls.frame, cls.meta = generate_dataframe(generator_config, seed=17)
        cls.data_path = cls.root / "sample.csv"
        cls.frame.to_csv(cls.data_path, index=False)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_generation_is_deterministic(self) -> None:
        config = deep_merge(
            GENERATOR_DEFAULT_CONFIG,
            {"n_records": 80, "n_athletes": 8},
        )
        first, first_meta = generate_dataframe(config, seed=11)
        second, second_meta = generate_dataframe(config, seed=11)
        pd.testing.assert_frame_equal(first, second)
        self.assertEqual(first_meta, second_meta)
        self.assertIn("action_subtype", first.columns)
        self.assertIn("venue", first.columns)

    def test_pipeline_outputs_and_reproducibility(self) -> None:
        fast_config = deep_merge(
            PIPELINE_DEFAULT_CONFIG,
            json.loads(
                (Path(__file__).parents[1] / "configs" / "analysis_fast.json").read_text(
                    encoding="utf-8"
                )
            ),
        )
        first = run_pipeline(
            data_path=self.data_path,
            output_dir=self.root / "first",
            seed=23,
            config=fast_config,
            primary_action_model="random_forest",
        )
        second = run_pipeline(
            data_path=self.data_path,
            output_dir=self.root / "second",
            seed=23,
            config=fast_config,
            primary_action_model="random_forest",
        )
        self.assertEqual(
            first["reproducibility"]["metrics_sha256"],
            second["reproducibility"]["metrics_sha256"],
        )
        self.assertEqual(
            first["reproducibility"]["selected_features_sha256"],
            second["reproducibility"]["selected_features_sha256"],
        )

        output = self.root / "first"
        expected = {
            "action_metrics.json",
            "quality_metrics.json",
            "feature_selection.csv",
            "feature_importance_all.csv",
            "importance_comparison.json",
            "baseline_comparison.json",
            "validation_predictions.csv",
            "error_attribution.csv",
            "error_attribution.json",
            "suspicious_labels.csv",
            "reproducibility.json",
        }
        self.assertTrue(all((output / name).exists() for name in expected))

        split = pd.read_csv(output / "split_assignment.csv")
        train_groups = set(split.loc[split["split"] == "train", "athlete_id"])
        test_groups = set(split.loc[split["split"] == "test", "athlete_id"])
        self.assertFalse(train_groups & test_groups)

        selection = pd.read_csv(output / "feature_selection.csv")
        rejected = selection[selection["status"] == "rejected"]
        self.assertTrue((rejected["reason_code"].fillna("") != "").all())

        attribution = json.loads(
            (output / "error_attribution.json").read_text(encoding="utf-8")
        )
        for record in attribution["records"]:
            self.assertIn(
                record["error_stage"],
                {"action_category", "quality_grade", "both_action_and_quality"},
            )
        comparison = compare_runs(
            self.root / "first",
            self.root / "second",
            output=self.root / "comparison.json",
        )
        self.assertTrue(comparison["conclusion_consistent"])
        self.assertEqual(
            comparison["selected_feature_comparison"]["jaccard"], 1.0
        )


if __name__ == "__main__":
    unittest.main()
