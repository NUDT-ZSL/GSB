import copy
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from match_candidates import (  # noqa: E402
    Ontology,
    build_report,
    load_json,
    q,
    resolve_candidate,
    run_cycle_probe,
    run_job,
)


class MatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_dir = ROOT / "data"
        cls.ontology = Ontology(load_json(cls.data_dir / "ontology_v1.json"))
        cls.ontology_v2 = Ontology(load_json(cls.data_dir / "ontology_v2.json"))
        cls.report = build_report(cls.data_dir)
        cls.job_data = load_json(cls.data_dir / "jobs_v1.json")
        cls.resumes = load_json(cls.data_dir / "resumes.json")["candidates"]
        cls.scarcity = {
            key: value["score"]
            for key, value in load_json(cls.data_dir / "scarcity.json")[
                "skills"
            ].items()
        }

    def test_modifier_stripping_and_mapping_methods(self):
        cases = {
            "K8s 运维（v1.28，生产）": ("skill.kubernetes", "synonym"),
            "Python 3.12": ("skill.python", "exact"),
            "熟悉 SQL（数据查询）": ("skill.sql", "exact"),
            "容器编排平台（生产）": (
                "skill.container_orchestration",
                "synonym",
            ),
            "流水线自动化": ("skill.ci_cd", "equivalent"),
            "无法识别的技能ZZZ": (None, "unresolved"),
        }
        for phrase, expected in cases.items():
            resolution = self.ontology.resolve(phrase)
            self.assertEqual(
                (resolution["normalized_skill_id"], resolution["mapping_method"]),
                expected,
                phrase,
            )

    def test_equivalence_and_deduplication(self):
        candidate = {
            "candidate_id": "T-DEDUP",
            "name": "测试",
            "experiences": [
                {
                    "id": "T-E1",
                    "company": "测试公司",
                    "title": "工程师",
                    "skills": ["Kubernetes", "K8s 运维（v1.28）"],
                },
                {
                    "id": "T-E2",
                    "company": "测试公司",
                    "title": "工程师",
                    "skills": ["流水线自动化", "CI/CD"],
                },
            ],
        }
        _, inventory, summary = resolve_candidate(candidate, self.ontology)
        by_id = {item["normalized_skill_id"]: item for item in inventory}
        self.assertEqual(len(inventory), 2)
        self.assertEqual(by_id["skill.kubernetes"]["deduplicated_occurrences"], 2)
        self.assertEqual(by_id["skill.kubernetes"]["primary_phrase"], "Kubernetes")
        self.assertEqual(by_id["skill.ci_cd"]["deduplicated_occurrences"], 2)
        self.assertEqual(summary["deduplicated_phrase_count"], 2)

    def test_upper_and_lower_direction(self):
        lower = self.ontology.compare("skill.kubernetes", "skill.container_orchestration")
        upper = self.ontology.compare("skill.container_orchestration", "skill.kubernetes")
        equivalent = self.ontology.compare(
            "skill.ci_pipeline", "skill.ci_cd"
        )
        self.assertEqual(lower["relation"], "lower")
        self.assertTrue(lower["coverage"])
        self.assertEqual(upper["relation"], "upper")
        self.assertFalse(upper["coverage"])
        self.assertLess(upper["similarity"], 1.0)
        self.assertIn("rel.kubernetes.narrower.container", upper["basis_edges"])
        self.assertEqual(equivalent["relation"], "equivalent")
        self.assertTrue(equivalent["coverage"])

    def test_requirement_match_preserves_synonym_evidence(self):
        candidate = next(
            item
            for item in self.report["jobs"]["job.sre"]["candidates"]
            if item["candidate_id"] == "C002"
        )
        ci_match = next(
            item
            for item in candidate["requirement_matches"]
            if item["requirement_id"] == "SRE-R3"
        )
        self.assertEqual(ci_match["relation"], "synonym")
        self.assertEqual(ci_match["candidate_mapping_method"], "synonym")
        self.assertIn(
            "lex.ci.continuous_integration", ci_match["basis_edges"]
        )

    def test_cycle_termination(self):
        probe = run_cycle_probe(
            self.data_dir, self.job_data["default_scoring_weights"]
        )
        self.assertTrue(probe["terminated"])
        self.assertTrue(probe["cycle_detected"])
        self.assertTrue(probe["coverage"])
        self.assertEqual(probe["relation"], "equivalent")
        self.assertEqual(
            probe["detected_cycles"], [["skill.cycle.a", "skill.cycle.b"]]
        )

    def test_gold_validation(self):
        self.assertTrue(self.report["validation"]["summary"]["all_passed"])
        self.assertEqual(self.report["validation"]["summary"]["failed_checks"], 0)
        gold = load_json(self.data_dir / "gold_labels.json")
        for job_id, expected_ranking in gold["rankings"].items():
            self.assertEqual(self.report["jobs"][job_id]["ranking"], expected_ranking)

    def test_score_components_equal_reported_score(self):
        for job in self.report["jobs"].values():
            for candidate in job["candidates"]:
                breakdown = candidate["score_breakdown"]
                component_sum = q(
                    sum(
                        (
                            q(component["weighted_points"])
                            for component in breakdown["components"].values()
                        ),
                        Decimal(0),
                    )
                )
                self.assertEqual(component_sum, q(candidate["score"]))
                self.assertEqual(
                    breakdown["score_decimal"], f"{Decimal(candidate['score']):.6f}"
                )

    def test_stable_sort_ties_use_candidate_id(self):
        sre = self.report["jobs"]["job.sre"]
        tied_scores = {
            item["candidate_id"]: item["score_micro_points"]
            for item in sre["candidates"]
            if item["candidate_id"] in {"C001", "C003", "C007"}
        }
        self.assertEqual(len(set(tied_scores.values())), 1)
        tied_order = [
            candidate_id
            for candidate_id in sre["ranking"]
            if candidate_id in tied_scores
        ]
        self.assertEqual(tied_order, ["C001", "C003", "C007"])
        operations = self.report["jobs"]["job.operations"]
        top_five = [
            item["candidate_id"]
            for item in operations["candidates"][:5]
        ]
        self.assertEqual(top_five, ["C003", "C005", "C006", "C007", "C008"])
        self.assertEqual(len({item["score_micro_points"] for item in operations["candidates"][:5]}), 1)

    def test_robustness_checks(self):
        robust = self.report["robustness"]
        self.assertTrue(robust["synonym_rewrite"]["normalized_skill_ids_equal"])
        self.assertTrue(robust["synonym_rewrite"]["score_equal"])
        self.assertTrue(
            robust["preferred_skill_rewrite"]["hard_conditions_equal"]
        )
        missing = robust["required_skill_removed"]
        self.assertTrue(missing["coverage_delta_recomputed"])
        self.assertTrue(missing["score_drop_recomputed_from_components"])
        self.assertEqual(
            missing["affected_components"], ["coverage", "hierarchy", "scarcity"]
        )

    def test_baseline_comparison_consistency(self):
        for job_id, comparison in self.report["baseline_comparison"].items():
            self.assertEqual(
                comparison["normalization_added_hits"],
                comparison["ontology_matched_requirement_pairs"]
                - comparison["baseline_exact_matched_requirement_pairs"],
            )
            self.assertGreater(comparison["normalization_added_hits"], 0)
            self.assertEqual(
                comparison["ontology_ranking"],
                self.report["jobs"][job_id]["ranking"],
            )
            self.assertEqual(
                comparison["baseline_ranking"],
                self.report["baseline"][job_id]["ranking"],
            )

    def test_version_comparison_and_ontology_changes(self):
        sre_change = self.report["version_comparison"]["jobs"]["job.sre"][
            "job_change"
        ]
        self.assertEqual(sre_change["added_recommended"], ["C003"])
        self.assertEqual(sre_change["exited_recommended"], ["C002"])
        self.assertEqual(
            sre_change["requirement_changes"]["hard_conditions_new"]["certifications"],
            [],
        )
        self.assertTrue(
            sre_change["requirement_changes"]["hard_conditions_changed"]
        )
        self.assertTrue(
            sre_change["requirement_changes"]["experience_target_changed"]
        )
        changed_rank_ids = {
            item["candidate_id"]
            for item in sre_change["rank_changes"]
            if item["old_rank"] != item["new_rank"]
        }
        self.assertIn("C005", changed_rank_ids)
        self.assertIn("C007", changed_rank_ids)
        normalization_changes = self.report["version_comparison"][
            "ontology_change"
        ]["normalization_changes"]
        changed_phrases = {item["phrase"] for item in normalization_changes}
        self.assertIn("容器平台（生产集群）", changed_phrases)
        self.assertIn("可观测性平台（日志与指标）", changed_phrases)
        platform_change = next(
            item
            for item in normalization_changes
            if item["phrase"] == "容器平台（生产集群）"
        )
        self.assertIsNone(platform_change["old"]["normalized_skill_id"])
        self.assertEqual(
            platform_change["new"]["normalized_skill_id"], "skill.kubernetes"
        )

    def test_preferred_skill_rewrite_does_not_touch_hard_conditions(self):
        job = next(item for item in self.job_data["jobs"] if item["id"] == "job.sre")
        original = next(item for item in self.resumes if item["candidate_id"] == "C001")
        rewritten = copy.deepcopy(original)
        for experience in rewritten["experiences"]:
            experience["skills"] = [
                "IaC" if phrase == "Terraform" else phrase
                for phrase in experience["skills"]
            ]
        before = run_job(
            job,
            self.ontology,
            self.scarcity,
            [original],
            self.job_data["default_scoring_weights"],
        )["candidates"][0]
        after = run_job(
            job,
            self.ontology,
            self.scarcity,
            [rewritten],
            self.job_data["default_scoring_weights"],
        )["candidates"][0]
        self.assertEqual(before["hard_conditions"], after["hard_conditions"])
        self.assertEqual(before["score_micro_points"], after["score_micro_points"])

    def test_json_inputs_and_report_are_serializable(self):
        serialized = json.dumps(self.report, ensure_ascii=False, sort_keys=True)
        self.assertIn("score_breakdown", serialized)
        self.assertIn("normalization_changes", serialized)


if __name__ == "__main__":
    unittest.main()
