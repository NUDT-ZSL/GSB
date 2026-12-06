from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverage_workbench.analysis import analyze_batch
from coverage_workbench.definitions import DefinitionError, load_definitions
from coverage_workbench.evaluation import evaluate_batch
from coverage_workbench.reporting import build_comparison
from coverage_workbench.samples import load_samples
from coverage_workbench.storage import (
    count_batch_rows,
    fetch_batch,
    list_batches,
    write_evaluation,
)
from coverage_workbench.synth import generate_suite

ROOT = Path(__file__).resolve().parents[1]


def _hash_tree(directory: Path) -> dict[str, str]:
    import hashlib

    result: dict[str, str] = {}
    for path in sorted(item for item in directory.iterdir() if item.is_file()):
        result[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


class SyntheticEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="coverage-tests-")
        cls.out = Path(cls.temp.name)
        cls.manifest = generate_suite(cls.out, seed=20261207, scenario="all")
        cls.definitions_path = cls.out / "definitions.json"
        cls.definitions = load_definitions(cls.definitions_path)
        cls.mixed_path = cls.out / "samples_mixed.jsonl"
        cls.mixed_batch, cls.mixed_samples = load_samples(cls.mixed_path)
        cls.mixed_result = evaluate_batch(
            cls.definitions,
            cls.mixed_batch,
            cls.mixed_samples,
        )
        cls.mixed_analysis = analyze_batch(cls.mixed_result)
        cls.mixed_truth = json.loads(
            (cls.out / "truth_mixed.json").read_text(encoding="utf-8")
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_interval_boundaries_and_synonym_resolution(self) -> None:
        defs = self.definitions
        self.assertEqual(defs.resolve_psa(39.999).interval_id, "psa_low")
        self.assertEqual(defs.resolve_psa(40.0).interval_id, "psa_mid")
        self.assertEqual(defs.resolve_psa(80.0).interval_id, "psa_high")
        self.assertEqual(defs.resolve_psa(200.0).interval_id, "psa_high")
        self.assertIsNone(defs.resolve_psa(200.0001))
        self.assertEqual(defs.resolve_backbone("Pyridine").canonical, "n_heterocycle")
        self.assertEqual(defs.resolve_backbone("降冰片烷").canonical, "bridged_bicyclic")
        self.assertIsNone(defs.resolve_backbone("螺环"))

    def test_truth_layers_match_every_sample(self) -> None:
        truth_by_id = {
            row["sample_id"]: row
            for row in (
                json.loads(line)
                for line in self.mixed_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        }
        self.assertEqual(
            self.mixed_result.metrics["total_samples"],
            self.mixed_truth["sample_count"],
        )
        self.assertEqual(
            self.mixed_result.metrics["layerable_samples"],
            self.mixed_truth["layerable_count"],
        )
        for assignment in self.mixed_result.assignments:
            truth = truth_by_id[assignment.sample.sample_id]
            if truth["truth_layerable"]:
                self.assertIsNotNone(assignment.key)
                self.assertEqual(
                    assignment.key,
                    (
                        truth["truth_backbone"],
                        truth["truth_psa_interval"],
                        truth["truth_mw_interval"],
                    ),
                )
            else:
                self.assertIsNone(assignment.key)
        reason_codes = {code for record in self.mixed_result.unlayerable_records for code in record["reason_codes"]}
        self.assertIn("unknown_backbone", reason_codes)
        self.assertIn("psa_out_of_range", reason_codes)

    def test_truth_counts_scoring_and_sparse_flags(self) -> None:
        definitions = self.definitions
        truth_counts = self.mixed_truth["layer_truth_counts"]
        layerable = self.mixed_result.metrics["layerable_samples"]
        layer_by_key = {
            (item["backbone"], item["psa_interval"], item["mw_interval"]): item
            for item in self.mixed_result.layers
        }
        for key, reference in definitions.reference_cells.items():
            layer = layer_by_key[key]
            expected_actual = truth_counts.get(
                f"{key[0]}|{key[1]}|{key[2]}",
                0,
            )
            self.assertEqual(layer["actual_count"], expected_actual)
            expected_count = reference.share * layerable
            self.assertAlmostEqual(layer["expected_count"], expected_count, places=9)
            prior = definitions.config.smoothing_alpha * reference.share
            expected_score = min(
                1.0,
                (expected_actual + prior) / (expected_count + prior),
            )
            self.assertAlmostEqual(
                layer["coverage_score"], expected_score, places=12
            )
            self.assertEqual(
                layer["is_sparse"],
                bool(expected_count > 0 and expected_score < reference.threshold),
            )
            self.assertAlmostEqual(
                layer["deficit"],
                max(0.0, expected_count - expected_actual),
                places=9,
            )
        self.assertGreater(
            self.mixed_result.metrics["aggregate_coverage"],
            0.0,
        )
        self.assertLess(
            self.mixed_result.metrics["expected_weighted_coverage_score"],
            1.0,
        )

    def test_gaps_are_cell_level_and_distinct_per_interval(self) -> None:
        sparse_keys = {
            (item["backbone"], item["psa_interval"], item["mw_interval"])
            for item in self.mixed_result.sparse_layers
        }
        gap_keys = {
            (item["backbone"], item["psa_interval"], item["mw_interval"])
            for item in self.mixed_analysis.gaps
            if item["gap_source"] == "sparse_layer"
        }
        self.assertEqual(sparse_keys, gap_keys)
        bridged_gaps = [
            item
            for item in self.mixed_analysis.gaps
            if item["backbone"] == "bridged_bicyclic"
            and item["gap_source"] == "sparse_layer"
        ]
        self.assertGreaterEqual(len(bridged_gaps), 2)
        self.assertEqual(
            len(
                {
                    (item["psa_interval"], item["mw_interval"])
                    for item in bridged_gaps
                }
            ),
            len(bridged_gaps),
        )
        for gap in bridged_gaps:
            self.assertGreater(gap["sample_deficit"], 0)
            self.assertEqual(gap["gap_type"], "missing_cell")
        self.assertEqual(
            len(
                [
                    item
                    for item in self.mixed_analysis.gaps
                    if item["gap_source"] == "unlayerable_record"
                ]
            ),
            self.mixed_result.metrics["unlayerable_samples"],
        )

    def test_attribution_branches_and_recommendations(self) -> None:
        bridged_attributions = {
            item["attribution"]
            for item in self.mixed_analysis.gaps
            if item["backbone"] == "bridged_bicyclic"
            and item["gap_source"] == "sparse_layer"
        }
        self.assertIn("condition_not_driven", bridged_attributions)
        high_positive_gaps = [
            item
            for item in self.mixed_analysis.gaps
            if item["psa_interval"] == "psa_high"
            and item["actual_count"] > 0
        ]
        self.assertTrue(
            any(item["attribution"] == "sampling_bias" for item in high_positive_gaps)
        )
        unlayerable_gaps = [
            item
            for item in self.mixed_analysis.gaps
            if item["gap_source"] == "unlayerable_record"
        ]
        for gap in unlayerable_gaps:
            self.assertEqual(gap["attribution"], "pending")
            self.assertTrue(gap["missing_evidence"])

        for recommendation in self.mixed_analysis.recommendations:
            if recommendation["target_backbone"]:
                self.assertIn(
                    recommendation["target_backbone"],
                    {item.canonical for item in self.definitions.backbones},
                )
                psa = self.definitions.psa_interval(
                    recommendation["target_psa_interval"]
                )
                mw = self.definitions.mw_interval(
                    recommendation["target_mw_interval"]
                )
                self.assertEqual(recommendation["target_psa_min"], psa.minimum)
                self.assertEqual(recommendation["target_psa_max"], psa.maximum)
                self.assertEqual(recommendation["target_mw_min"], mw.minimum)
                self.assertEqual(recommendation["target_mw_max"], mw.maximum)
                self.assertIn(psa.label, recommendation["suggested_condition_text"])
                self.assertIn(mw.label, recommendation["suggested_condition_text"])

    def test_verdict_is_multi_metric_and_attribution_aware(self) -> None:
        analysis = self.mixed_analysis
        metrics = self.mixed_result.metrics
        self.assertEqual(analysis.verdict, "not_usable")
        self.assertIn(str(metrics["sparse_layer_count"]), analysis.conclusion)
        self.assertIn(str(metrics["uncovered_backbone_count"]), analysis.conclusion)
        self.assertIn("condition_not_driven=", analysis.conclusion)
        self.assertIn("sampling_bias=", analysis.conclusion)
        trigger_categories = {
            item["category"] for item in analysis.conclusion_triggers
        }
        self.assertIn("aggregate_coverage", trigger_categories)
        self.assertIn("critical_gap_attribution", trigger_categories)
        self.assertIn("uncovered_backbone", trigger_categories)


class AttributionBranchTests(unittest.TestCase):
    DEFINITIONS = {
        "schema_version": "1",
        "backbones": [
            {
                "canonical": "benzene",
                "label": "苯环",
                "synonyms": ["苯环"],
                "text_keywords": ["苯环"],
            },
            {
                "canonical": "n_heterocycle",
                "label": "含氮杂环",
                "synonyms": ["含氮杂环"],
                "text_keywords": ["含氮杂环"],
                "critical": True,
            },
        ],
        "psa_intervals": [
            {
                "id": "psa_low",
                "label": "低极性",
                "min": 0,
                "max": 40,
                "include_min": True,
                "include_max": False,
                "text_keywords": ["低极性"],
            },
            {
                "id": "psa_high",
                "label": "高极性",
                "min": 80,
                "max": 200,
                "include_min": True,
                "include_max": True,
                "text_keywords": ["高极性"],
                "critical": True,
            },
        ],
        "mw_intervals": [
            {
                "id": "mw_all",
                "label": "0-400",
                "min": 0,
                "max": 400,
                "include_min": True,
                "include_max": True,
                "text_keywords": ["分子量"],
            }
        ],
        "reference_distribution": [
            {
                "backbone": "benzene",
                "psa_interval": "psa_low",
                "mw_interval": "mw_all",
                "expected_share": 0.5,
            },
            {
                "backbone": "n_heterocycle",
                "psa_interval": "psa_high",
                "mw_interval": "mw_all",
                "expected_share": 0.5,
            },
        ],
        "coverage": {
            "min_coverage_score": 0.8,
            "smoothing_alpha": 0.5,
            "model_concentration_threshold": 0.6,
        },
        "attribution": {"model_concentration_threshold": 0.6},
    }

    def _evaluate(
        self,
        rows: list[dict[str, object]],
    ) -> tuple[object, object, dict[str, object]]:
        temp = tempfile.TemporaryDirectory(prefix="coverage-attribution-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        definitions_path = root / "definitions.json"
        definitions_path.write_text(
            json.dumps(self.DEFINITIONS, ensure_ascii=False),
            encoding="utf-8",
        )
        samples_path = root / "samples.jsonl"
        samples_path.write_text(
            "".join(
                json.dumps(row, ensure_ascii=False) + "\n" for row in rows
            ),
            encoding="utf-8",
        )
        definitions = load_definitions(definitions_path)
        batch, samples = load_samples(samples_path)
        result = evaluate_batch(definitions, batch, samples)
        analysis = analyze_batch(result)
        target_gap = next(
            item
            for item in analysis.gaps
            if item["backbone"] == "n_heterocycle"
            and item["psa_interval"] == "psa_high"
        )
        recommendation = next(
            item
            for item in analysis.recommendations
            if item["gap_id"] == target_gap["gap_id"]
        )
        return result, analysis, {
            "gap": target_gap,
            "recommendation": recommendation,
        }

    def _base_row(
        self,
        *,
        condition_text: str,
        source_model: str | None = "model_A",
        sample_id: str = "S1",
    ) -> dict[str, object]:
        row: dict[str, object] = {
            "sample_id": sample_id,
            "batch_id": "B1",
            "condition_text": condition_text,
            "scaffold": "苯环",
            "psa": 20.0,
            "mw": 300.0,
        }
        if source_model is not None:
            row["source_model"] = source_model
        return row

    def test_condition_not_driven(self) -> None:
        _, _, details = self._evaluate(
            [
                self._base_row(
                    condition_text="目标骨架：苯环；低极性；分子量 0-400"
                )
            ]
        )
        gap = details["gap"]
        recommendation = details["recommendation"]
        self.assertEqual(gap["attribution"], "condition_not_driven")
        self.assertIn("backbone_text", gap["missing_text_elements"])
        self.assertIn("psa_text", gap["missing_text_elements"])
        self.assertEqual(recommendation["action"], "supplement_condition_text")
        self.assertIn("含氮杂环", recommendation["suggested_condition_text"])
        self.assertIn("高极性", recommendation["suggested_condition_text"])
        self.assertGreaterEqual(recommendation["additional_samples"], 1)

    def test_sampling_bias(self) -> None:
        _, _, details = self._evaluate(
            [
                self._base_row(
                    condition_text="目标骨架：含氮杂环；高极性；分子量 0-400"
                )
            ]
        )
        gap = details["gap"]
        recommendation = details["recommendation"]
        self.assertEqual(gap["attribution"], "sampling_bias")
        self.assertEqual(gap["missing_evidence"], [])
        self.assertEqual(recommendation["action"], "rebalance_sampling")
        mix = recommendation["target_mix_json"]
        self.assertEqual(mix["psa_interval_share"], 0.5)
        self.assertGreater(mix["additional_samples"], 0)

    def test_pending_missing_model(self) -> None:
        _, _, details = self._evaluate(
            [
                self._base_row(
                    condition_text="目标骨架：含氮杂环；高极性；分子量 0-400",
                    source_model=None,
                )
            ]
        )
        gap = details["gap"]
        recommendation = details["recommendation"]
        self.assertEqual(gap["attribution"], "pending")
        self.assertIn("sample_source_model", gap["missing_evidence"])
        self.assertEqual(recommendation["action"], "collect_evidence")

    def test_pending_missing_condition_text(self) -> None:
        _, _, details = self._evaluate(
            [self._base_row(condition_text="")]
        )
        gap = details["gap"]
        self.assertEqual(gap["attribution"], "pending")
        self.assertIn("condition_text", gap["missing_evidence"])

    def test_pending_weak_model_concentration(self) -> None:
        _, _, details = self._evaluate(
            [
                self._base_row(
                    condition_text="目标骨架：含氮杂环；高极性；分子量 0-400",
                    source_model="model_A",
                    sample_id="S1",
                ),
                self._base_row(
                    condition_text="目标骨架：含氮杂环；高极性；分子量 0-400",
                    source_model="model_B",
                    sample_id="S2",
                ),
            ]
        )
        gap = details["gap"]
        self.assertEqual(gap["attribution"], "pending")
        self.assertIn("model_sampling_concentration", gap["missing_evidence"])

    def test_unlayerable_is_not_snapped(self) -> None:
        _, analysis, _ = self._evaluate(
            [
                self._base_row(
                    condition_text="目标骨架：苯环；低极性；分子量 0-400"
                ),
                {
                    "sample_id": "S2",
                    "batch_id": "B1",
                    "condition_text": "未知骨架",
                    "scaffold": "螺环",
                    "psa": 20.0,
                    "mw": 300.0,
                    "source_model": "model_A",
                },
                {
                    "sample_id": "S3",
                    "batch_id": "B1",
                    "condition_text": "越界性质",
                    "scaffold": "苯环",
                    "psa": 250.0,
                    "mw": 300.0,
                    "source_model": "model_A",
                },
            ]
        )
        unlayerable = [
            item
            for item in analysis.gaps
            if item["gap_source"] == "unlayerable_record"
        ]
        self.assertEqual(len(unlayerable), 2)
        self.assertTrue(all(item["attribution"] == "pending" for item in unlayerable))


class StorageAndReproducibilityTests(unittest.TestCase):
    def test_reference_cell_validation_rejects_duplicates(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="coverage-invalid-")
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "bad.json"
        definitions = AttributionBranchTests.DEFINITIONS.copy()
        definitions["reference_distribution"] = [
            definitions["reference_distribution"][0],
            definitions["reference_distribution"][0],
        ]
        path.write_text(json.dumps(definitions), encoding="utf-8")
        with self.assertRaises(DefinitionError):
            load_definitions(path)

    def test_sqlite_replace_and_historical_batch_lookup(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="coverage-db-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        generate_suite(root / "data", seed=20261207, scenario="mixed")
        generate_suite(root / "data2", seed=20261207, scenario="rare_missing")
        definitions_path = root / "data" / "definitions.json"
        definitions = load_definitions(definitions_path)
        definitions_path2 = root / "data2" / "definitions.json"
        definitions2 = load_definitions(definitions_path2)
        mixed_path = root / "data" / "samples_mixed.jsonl"
        rare_path = root / "data2" / "samples_rare_missing.jsonl"
        mixed_batch, mixed_samples = load_samples(mixed_path)
        rare_batch, rare_samples = load_samples(rare_path)
        mixed_result = evaluate_batch(definitions, mixed_batch, mixed_samples)
        mixed_analysis = analyze_batch(mixed_result)
        rare_result = evaluate_batch(definitions2, rare_batch, rare_samples)
        rare_analysis = analyze_batch(rare_result)
        db_path = root / "results.sqlite3"
        write_evaluation(
            db_path,
            mixed_result,
            mixed_analysis,
            definitions_path,
            mixed_path,
            created_at="2026-12-07T00:00:00+00:00",
        )
        first_counts = count_batch_rows(db_path, mixed_batch)
        write_evaluation(
            db_path,
            mixed_result,
            mixed_analysis,
            definitions_path,
            mixed_path,
            created_at="2026-12-07T01:00:00+00:00",
        )
        second_counts = count_batch_rows(db_path, mixed_batch)
        self.assertEqual(first_counts, second_counts)
        self.assertEqual(
            first_counts["sample_assignments"],
            mixed_result.metrics["total_samples"],
        )
        write_evaluation(
            db_path,
            rare_result,
            rare_analysis,
            definitions_path2,
            rare_path,
        )
        batches = list_batches(db_path)
        self.assertEqual(len(batches), 2)
        self.assertEqual(
            {item["batch_id"] for item in batches},
            {mixed_batch, rare_batch},
        )
        stored = fetch_batch(db_path, mixed_batch)
        self.assertIsNotNone(stored)
        self.assertEqual(stored["verdict"], "not_usable")
        self.assertEqual(len(stored["layers"]), len(mixed_result.layers))
        self.assertEqual(len(stored["gaps"]), len(mixed_analysis.gaps))
        self.assertEqual(
            len(stored["recommendations"]),
            len(mixed_analysis.recommendations),
        )
        comparison = build_comparison(stored, fetch_batch(db_path, rare_batch))
        self.assertIn("layer_changes", comparison)
        self.assertEqual(comparison["base_batch_id"], mixed_batch)
        self.assertEqual(comparison["target_batch_id"], rare_batch)

    def test_same_seed_is_byte_reproducible(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="coverage-repro-")
        self.addCleanup(temp.cleanup)
        left = Path(temp.name) / "left"
        right = Path(temp.name) / "right"
        generate_suite(left, seed=777, scenario="all")
        generate_suite(right, seed=777, scenario="all")
        self.assertEqual(_hash_tree(left), _hash_tree(right))
        other = Path(temp.name) / "other"
        generate_suite(other, seed=778, scenario="all")
        self.assertNotEqual(
            (left / "samples_mixed.jsonl").read_text(encoding="utf-8"),
            (other / "samples_mixed.jsonl").read_text(encoding="utf-8"),
        )
        left_truth = json.loads(
            (left / "truth_mixed.json").read_text(encoding="utf-8")
        )
        right_truth = json.loads(
            (right / "truth_mixed.json").read_text(encoding="utf-8")
        )
        self.assertEqual(left_truth, right_truth)


class CliTests(unittest.TestCase):
    def test_generate_evaluate_report_and_compare_cli(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="coverage-cli-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        commands = [
            [
                sys.executable,
                "-m",
                "coverage_workbench",
                "generate",
                "--out-dir",
                str(root / "data"),
                "--scenario",
                "mixed",
                "--seed",
                "4242",
            ],
            [
                sys.executable,
                "-m",
                "coverage_workbench",
                "evaluate",
                "--definitions",
                str(root / "data" / "definitions.json"),
                "--samples",
                str(root / "data" / "samples_mixed.jsonl"),
                "--db",
                str(root / "results.sqlite3"),
            ],
            [
                sys.executable,
                "-m",
                "coverage_workbench",
                "report",
                "--db",
                str(root / "results.sqlite3"),
                "--batch-id",
                "synth-mixed-s4242",
            ],
        ]
        stdout = ""
        for command in commands:
            completed = subprocess.run(
                command,
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            stdout += completed.stdout
        self.assertTrue((root / "results.sqlite3").exists())
        self.assertIn("总体结论:", stdout)
        self.assertIn("SQLite:", stdout)


if __name__ == "__main__":
    unittest.main()
