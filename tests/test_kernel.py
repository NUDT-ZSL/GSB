from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from glaze_selector.engine import Selector
from glaze_selector.generator import generate_demo
from glaze_selector.loader import load_batch
from glaze_selector.storage import write_result_with_batch
from glaze_selector.verify import validate_database, verify_result


class KernelAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.demo = cls.root / "demo"
        generate_demo(
            cls.demo,
            recipes=8_000,
            samples=32_000,
            materials=400,
            demands=100,
            seed=314159,
        )
        cls.batch = load_batch(cls.demo)
        selector = Selector(cls.batch)
        cls.result = selector.run(elapsed_seconds=1.0, peak_rss_mib=100.0)
        cls.db = cls.root / "results.sqlite3"
        cls.json = cls.root / "results.json"
        cls.storage_summary = write_result_with_batch(
            cls.result, cls.batch, cls.db, cls.json
        )

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_source_acceptance(self):
        checks = verify_result(self.result, self.batch)
        self.assertTrue(checks["zero_violation_passed"], checks)
        self.assertTrue(checks["preference_passed"], checks)
        self.assertEqual(checks["accepted_constraint_violation_count"], 0)
        self.assertEqual(checks["top10_mean_violation_count"], 0)
        self.assertEqual(checks["rejection_reason_issue_count"], 0)
        self.assertEqual(checks["evidence_issue_count"], 0)
        self.assertEqual(checks["empty_inserted_candidate_count"], 0)
        self.assertEqual(checks["relaxation_issue_count"], 0)
        self.assertEqual(checks["overlap_missing_count"], 0)
        self.assertEqual(checks["metric_mismatch_count"], 0)

    def test_sqlite_acceptance(self):
        checks = validate_database(self.db)
        self.assertTrue(checks["passed"], checks)
        self.assertEqual(checks["accepted_constraint_violation_count"], 0)
        self.assertEqual(checks["evidence_issue_count"], 0)
        self.assertEqual(checks["overlap_missing_count"], 0)

    def test_both_preferences_have_common_fully_valid_candidates(self):
        nonempty = [item for item in self.result.demand_results if not item.empty]
        self.assertTrue(nonempty)
        for item in nonempty:
            hue_ids = {candidate.recipe_id for candidate in item.rankings["hue"]}
            cost_ids = {candidate.recipe_id for candidate in item.rankings["cost"]}
            overlap_ids = {row["recipe_id"] for row in item.overlap}
            self.assertEqual(hue_ids, cost_ids)
            self.assertEqual(hue_ids, overlap_ids)
            for candidate in item.rankings["hue"]:
                self.assertGreaterEqual(len(candidate.evidence_sample_ids), 1)
                self.assertLessEqual(len(candidate.evidence_sample_ids), 12)
                self.assertEqual(
                    len(candidate.evidence_sample_ids),
                    len(candidate.evidence_batch_ids),
                )

    def test_empty_demands_have_relaxation_table_and_no_candidates(self):
        empties = [item for item in self.result.demand_results if item.empty]
        self.assertTrue(empties)
        for item in empties:
            self.assertFalse(item.rankings["hue"])
            self.assertFalse(item.rankings["cost"])
            self.assertFalse(item.rejections)
            self.assertTrue(item.relaxations)
            for relaxation in item.relaxations:
                self.assertIn(relaxation.status, {"relaxed", "not_relaxable"})
                if relaxation.status == "relaxed":
                    self.assertIsNotNone(relaxation.relaxed_value)
                else:
                    self.assertIsNone(relaxation.relaxed_value)

    def test_rejections_have_one_matching_reason(self):
        valid_reasons = {
            "色差超限",
            "成本超限",
            "温度带不符",
            "透明度不符",
            "含铅限制",
            "库存不足",
            "缺陷率过高",
        }
        for item in self.result.demand_results:
            for rejection in item.rejections:
                self.assertIn(rejection.reason, valid_reasons)
                self.assertFalse(rejection.stock_ok and rejection.reason == "库存不足")

    def test_json_document_contains_positions_and_metrics(self):
        with self.json.open("r", encoding="utf-8") as handle:
            document = json.load(handle)
        self.assertEqual(document["schema_version"], 1)
        self.assertEqual(len(document["demands"]), 100)
        nonempty = [item for item in document["demands"] if not item["empty_conclusion"]]
        self.assertTrue(nonempty)
        for demand in nonempty:
            for preference in ("hue", "cost"):
                self.assertTrue(demand["rankings"][preference])
                for position, candidate in enumerate(
                    demand["rankings"][preference], 1
                ):
                    self.assertEqual(candidate["position"], position)
                    self.assertEqual(candidate["status"], "producible")
                    for key in (
                        "delta_e",
                        "unit_cost",
                        "firing_temperature",
                        "transparency",
                    ):
                        self.assertIsNotNone(candidate[key])


class AliasAndRelaxationTest(unittest.TestCase):
    def test_chinese_field_aliases_and_lch_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "原料.csv").write_text(
                "原料编号,单价,库存,氧化物\n"
                "A,10,100,SiO2\n"
                "B,20,100,Al2O3\n"
                "C,30,100,PbO\n",
                encoding="utf-8",
            )
            (root / "配方.csv").write_text(
                "配方编号,组分,烧成温度,透明度,含铅,单件质量kg\n"
                'R1,"{""A"":70,""B"":30}",1250,透明,否,1\n'
                'R2,"{""A"":50,""C"":50}",1250,半透明,是,1\n',
                encoding="utf-8",
            )
            (root / "试片.csv").write_text(
                "试片编号,配方编号,烧成批次,明度,色相,彩度,透明度,冰裂,针孔\n"
                "S1,R1,K1,60,0,5,透明,0,0\n"
                "S2,R2,K2,61,0,5,半透明,0,0\n",
                encoding="utf-8",
            )
            (root / "需求.csv").write_text(
                "需求编号,偏好,目标明度,目标色相,目标彩度,允许色差,成本上限,"
                "温度下限,温度上限,透明度要求,是否允许含铅,缺陷率上限\n"
                "D1,色相优先,60,0,5,1,16,1200,1300,透明,否,0.2\n"
                "D2,成本优先,60,0,5,1,16,1200,1300,透明,否,0.2\n",
                encoding="utf-8",
            )
            batch = load_batch(root)
            self.assertEqual(len(batch.recipes.recipe_ids), 2)
            self.assertEqual(batch.demands[0].preference, "hue")
            self.assertEqual(batch.demands[1].preference, "cost")
            selector = Selector(batch)
            results = {item.demand.demand_id: item for item in selector.run(
                elapsed_seconds=1.0, peak_rss_mib=50.0
            ).demand_results}
            self.assertFalse(results["D1"].empty)
            self.assertFalse(results["D2"].empty)
            self.assertEqual(results["D1"].rankings["hue"][0].recipe_id, "R1")
            self.assertEqual(results["D1"].rankings["cost"][0].recipe_id, "R1")
            self.assertEqual(results["D1"].rankings["hue"][0].unit_cost, 13.0)
            self.assertTrue(results["D1"].rankings["hue"][0].evidence_sample_ids)

    def test_relaxation_is_bounded_by_observed_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "materials.csv").write_text(
                "material_id,unit_price,stock_kg\nA,10,100\n", encoding="utf-8"
            )
            (root / "recipes.csv").write_text(
                "recipe_id,components,firing_temperature,transparency\n"
                'R1,"{""A"":100}",1250,透明\n',
                encoding="utf-8",
            )
            (root / "samples.csv").write_text(
                "sample_id,recipe_id,batch_id,l,a,b\n"
                "S1,R1,B1,60,0,5\n",
                encoding="utf-8",
            )
            (root / "demands.csv").write_text(
                "demand_id,preference,target_l,target_a,target_b,allowed_delta_e,"
                "cost_cap,temp_min,temp_max,transparency_requirement,allow_lead,"
                "max_defect_rate\n"
                "D1,hue,60,0,5,0.001,5,1200,1300,透明,0,0.2\n",
                encoding="utf-8",
            )
            batch = load_batch(root)
            item = Selector(batch).evaluate_demand(batch.demands[0])
            self.assertTrue(item.empty)
            by_name = {row.constraint: row for row in item.relaxations}
            self.assertEqual(by_name["cost"].status, "relaxed")
            self.assertAlmostEqual(by_name["cost"].relaxed_value, 10.0)
            self.assertEqual(by_name["color"].status, "not_relaxable")
            self.assertIsNone(by_name["color"].relaxed_value)


if __name__ == "__main__":
    unittest.main()
