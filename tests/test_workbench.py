from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from generate_sample import build_input
from research_workbench.normalization import (
    SkillLexicon,
    SkillFamily,
    normalize_skill_phrase,
    title_fragments,
)
from research_workbench.pipeline import run_workbench
from tests.independent_reference import (
    cluster_at_threshold,
    coverage_gap_entry_ids,
    select_representative,
    similarity_matrix,
)


class NormalizationTests(unittest.TestCase):
    def test_width_case_and_traditional_normalization(self) -> None:
        fragments = title_fragments("ＧＲＩＤ  新能源並網穩定性，Control！")
        self.assertEqual(fragments, ["grid", "新能源并网稳定性", "control"])

    def test_skill_alias_superset_and_unmapped_families(self) -> None:
        lexicon = SkillLexicon(
            [
                SkillFamily(
                    family_id="F_GRID",
                    canonical="新能源并网稳定性",
                    aliases=("grid stability", "并网稳定"),
                    superset_terms=("高比例新能源并网稳定性分析",),
                )
            ]
        )
        self.assertEqual(lexicon.map_term("Grid-Stability"), "F_GRID")
        self.assertEqual(
            lexicon.map_term("高比例新能源并网稳定性分析"), "F_GRID"
        )
        self.assertEqual(
            lexicon.map_term("氢能储运安全"),
            f"{SkillLexicon.UNMAPPED_PREFIX}{normalize_skill_phrase('氢能储运安全')}",
        )


class SampleAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.input_path = self.temp_path / "input.json"
        self.output_path = self.temp_path / "output.json"
        self.input_path.write_text(
            json.dumps(build_input(20261202), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.output = run_workbench(self.input_path, self.output_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_three_direction_clusters_and_summary(self) -> None:
        summary = self.output["coverage_summary"]
        self.assertEqual(summary["cluster_count"], 3)
        self.assertEqual(summary["clustered_entry_count"], 15)
        self.assertEqual(summary["cluster_member_sum"], 15)
        self.assertTrue(summary["cluster_member_sum_matches_partition"])
        self.assertEqual(summary["manual_completion_count"], 2)
        self.assertEqual(summary["neutral_skill_entry_count"], 1)
        self.assertEqual(summary["neutral_outcome_type_entry_count"], 3)
        self.assertEqual(summary["coverage_gap_count"], 1)
        self.assertEqual(summary["suspected_duplicate_count"], 4)
        self.assertEqual(summary["suspected_duplicate_pair_count"], 2)
        self.assertIsNone(summary["differentiation_warning"])

        actual_partitions = {
            frozenset(cluster["member_ids"]) for cluster in self.output["clusters"]
        }
        self.assertEqual(
            actual_partitions,
            {
                frozenset({"A01", "A02", "A03", "A04", "A05"}),
                frozenset({"B01", "B02", "B03", "B04", "B05", "B06"}),
                frozenset({"C01", "C02", "C03", "C04"}),
            },
        )
        representatives = {
            representative_id
            for representative_id in (
                cluster["representative_id"] for cluster in self.output["clusters"]
            )
        }
        self.assertEqual(representatives, {"A01", "B01", "C02"})
        for cluster in self.output["clusters"]:
            self.assertEqual(
                len(cluster["representative_basis"]["candidates"]),
                cluster["entry_count"],
            )

    def test_coverage_gap_manual_and_duplicate_anomalies(self) -> None:
        gap_records = [
            (cluster["cluster_id"], item)
            for cluster in self.output["clusters"]
            for item in cluster["coverage_differences"]
            if item["coverage_gap"]
        ]
        self.assertEqual(len(gap_records), 1)
        self.assertEqual(gap_records[0][1]["entry_id"], "B06")
        self.assertEqual(
            gap_records[0][1]["coverage_gap_skill_family_ids"],
            ["F_FREQUENCY_SUPPORT"],
        )
        self.assertEqual(
            self.output["coverage_summary"]["manual_completion_entry_ids"],
            ["M01", "M02"],
        )
        duplicate_pairs = [
            (item["left_id"], item["right_id"], item["title_similarity"])
            for item in self.output["suspected_duplicates"]
        ]
        self.assertEqual(
            duplicate_pairs,
            [("B01", "B05", 1.0), ("A01", "A04", 0.85714286)],
        )

    def test_threshold_scan_reports_multiple_candidate_counts(self) -> None:
        sensitivity = self.output["threshold_sensitivity"]
        self.assertTrue(sensitivity["multiple_cluster_counts_observed"])
        selected = [
            record
            for record in sensitivity["candidate_cluster_counts"]
            if record["cluster_count"] == 3
        ]
        self.assertEqual(len(selected), 1)
        self.assertLessEqual(selected[0]["min_intercluster_similarity"], 0.37)

    def test_independent_similarity_recomputes_partition_and_representatives(self) -> None:
        entries = [
            entry
            for entry in self.output["normalization"]["entries"]
            if entry["eligible_for_clustering"]
        ]
        type_weights = self.output["normalization"]["outcome_type_mapping"][
            "normalized_weights"
        ]
        matrix = similarity_matrix(entries, type_weights, self.output["parameters"])
        recomputed = cluster_at_threshold(
            entries,
            matrix,
            self.output["parameters"]["similarity_threshold"],
        )
        reported = [
            frozenset(cluster["member_ids"]) for cluster in self.output["clusters"]
        ]
        self.assertEqual(recomputed, sorted(reported, key=lambda item: tuple(item)))

        entries_by_id = {entry["id"]: entry for entry in entries}
        query_skills = {
            family["family_id"]
            for family in self.output["normalization"]["skill_family_mapping"][
                "families"
            ]
        }
        query_types = set(type_weights)
        weights = self.output["parameters"]["representative_weights"]
        for cluster in reported:
            representative_id = select_representative(
                cluster,
                entries_by_id,
                matrix,
                query_skills,
                query_types,
                weights,
            )
            reported_record = next(
                item
                for item in self.output["clusters"]
                if frozenset(item["member_ids"]) == cluster
            )
            self.assertEqual(reported_record["representative_id"], representative_id)
            expected_gaps = coverage_gap_entry_ids(
                cluster, entries_by_id, representative_id
            )
            self.assertEqual(
                reported_record["coverage_gap_entry_ids"], expected_gaps
            )

    def test_repeated_run_is_byte_identical(self) -> None:
        second_path = self.temp_path / "output_second.json"
        run_workbench(self.input_path, second_path)
        self.assertEqual(self.output_path.read_bytes(), second_path.read_bytes())

    def test_single_cluster_emits_differentiation_warning(self) -> None:
        single_input = {
            "query_intent": {
                "skill_terms": [
                    {
                        "family_id": "F_ONLY",
                        "canonical": "唯一技能",
                        "aliases": [],
                    }
                ],
                "outcome_type_weights": {"重点项目": 1.0},
            },
            "clustering": {"similarity_threshold": 0.5},
            "entries": [
                {
                    "id": "ONE",
                    "title": "唯一 研究 条目",
                    "skills": ["唯一技能"],
                    "outcome_types": ["重点项目"],
                }
            ],
        }
        input_path = self.temp_path / "single_input.json"
        output_path = self.temp_path / "single_output.json"
        input_path.write_text(json.dumps(single_input, ensure_ascii=False), encoding="utf-8")
        output = run_workbench(input_path, output_path)
        self.assertEqual(output["coverage_summary"]["cluster_count"], 1)
        self.assertEqual(
            output["coverage_summary"]["differentiation_warning"], "区分度不足"
        )
        self.assertEqual(output["coverage_summary"]["alerts"], ["区分度不足"])


if __name__ == "__main__":
    unittest.main()
