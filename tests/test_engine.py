import copy
import json
import os
import tempfile
import unittest

from forest_engine.compare import compare_executions
from forest_engine.compiler import compile_plan, load_compiled_source, write_compiled_source
from forest_engine.errors import PlanError
from forest_engine.executor import execute_compiled, execute_interpreted
from forest_engine.fusion import build_fusion_mapping, build_fusion_stages
from forest_engine.loader import load_dataset, load_plan
from forest_engine.result import ExecutionResult


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.path.join(ROOT, "samples")


def load_sample_assets():
    with open(os.path.join(SAMPLES, "fire_patrol_plan.json"), encoding="utf-8") as handle:
        plan_raw = json.load(handle)
    with open(os.path.join(SAMPLES, "fire_patrol_data.json"), encoding="utf-8") as handle:
        data_raw = json.load(handle)
    dataset = load_dataset(data_raw)
    plan = load_plan(plan_raw, schema=dataset.schema)
    return plan, dataset


def run_both(plan, dataset, batch_size):
    stages = build_fusion_stages(plan)
    memory_program = compile_plan(plan, stages=stages)
    memory = execute_compiled(
        plan, dataset, memory_program, batch_size=batch_size, path="compiled_memory"
    )
    interpreted = execute_interpreted(plan, dataset, batch_size=batch_size)
    return stages, memory_program, memory, interpreted


class ForestEngineTests(unittest.TestCase):
    def test_sample_compiled_interpreted_and_source_reload_match(self):
        plan, dataset = load_sample_assets()
        stages, program, compiled, interpreted = run_both(plan, dataset, 4)
        with tempfile.TemporaryDirectory() as tmp:
            source_path = os.path.join(tmp, "compiled_plan.py")
            write_compiled_source(program, source_path)
            reloaded_program = load_compiled_source(source_path, plan, stages=stages)
            reloaded = execute_compiled(
                plan,
                dataset,
                reloaded_program,
                batch_size=4,
                path="compiled_source",
            )
            reload_report = compare_executions(compiled, reloaded)
            self.assertTrue(reload_report["ok"], reload_report["differences"][:3])

        report = compare_executions(compiled, interpreted)
        self.assertTrue(report["ok"], report["differences"][:3])
        self.assertEqual(report["batches_compared"], 3)
        self.assertGreaterEqual(report["groups_compared"], 7)
        self.assertEqual(
            report["nodes_compared"],
            len(compiled.payload["node_evaluations"]),
        )
        self.assertEqual(compiled.payload["batch_count"], 3)
        self.assertEqual(compiled.payload["result_group_count"], 4)
        self.assertEqual(
            [(batch["batch_rows"], batch["filtered_rows"], batch["is_tail"]) for batch in compiled.payload["batches"]],
            [(4, 3, False), (4, 2, False), (2, 2, True)],
        )

        groups = {
            tuple(group["group_key"]): group["values"]
            for group in compiled.payload["result"]
        }
        self.assertEqual(groups[("A", "P1")]["fire_total"], 4)
        self.assertEqual(groups[("A", "P1")]["patrol_miles_total"], 19.5)
        self.assertEqual(groups[("A", "P1")]["temperature_avg"], 24.5)
        self.assertEqual(groups[("A", "P1")]["temperature_non_null_count"], 2)
        self.assertEqual(groups[("A", "P1")]["temperature_row_count"], 3)
        self.assertEqual(groups[("A", "P1")]["patrol_miles_empty_zero"], 19.5)
        self.assertEqual(groups[("A", "P1")]["fire_total_propagate"], 4)
        self.assertIsNone(groups[("A", "P1")]["temperature_avg_propagate"])
        self.assertEqual(groups[("A", "P2")]["fire_total"], 3)
        self.assertEqual(groups[("A", "P2")]["patrol_miles_total"], 13.75)
        self.assertIsNone(groups[("A", "P2")]["fire_total_propagate"])
        self.assertIsNone(groups[("B", "P2")]["fire_total"])
        self.assertIsNone(groups[("B", "P2")]["patrol_miles_total"])
        self.assertEqual(groups[("B", "P2")]["temperature_non_null_count"], 0)
        self.assertEqual(groups[("B", "P2")]["temperature_row_count"], 1)
        self.assertEqual(groups[("B", "P2")]["patrol_miles_empty_zero"], 0.0)

    def test_fusion_mapping_and_node_evaluations(self):
        plan, dataset = load_sample_assets()
        stages, program, compiled, interpreted = run_both(plan, dataset, 4)
        mapping = build_fusion_mapping(
            plan, stages, compiled.payload["node_evaluations"]
        )
        self.assertEqual(len(mapping["fused_products"]), 1)
        fused = mapping["fused_products"][0]
        self.assertEqual(
            fused["source_operators"], ["filter_events", "project_measures"]
        )
        self.assertIn("and_main", fused["covered_node_ids"])
        self.assertIn("proj_risk_index", fused["covered_node_ids"])
        ledger = {item["node_id"]: item for item in mapping["node_ledger"]}
        self.assertEqual(ledger["and_main"]["evaluation_count"], 10)
        self.assertEqual(ledger["and_main"]["role"], "fused_filter")
        self.assertEqual(ledger["proj_risk_index"]["evaluation_count"], 7)
        self.assertEqual(ledger["proj_risk_index"]["role"], "fused_project")
        self.assertEqual(ledger["agg_fire_total"]["evaluation_count"], 7)
        self.assertEqual(ledger["agg_fire_total"]["stage_kind"], "aggregate")

    def test_direct_functions_preserve_type_promotion_and_null_propagation(self):
        plan, dataset = load_sample_assets()
        _, program, _, _ = run_both(plan, dataset, 4)
        risk_index = program.expr_function("proj_risk_index")
        compare_temp = program.expr_function("cmp_temperature_ge_20")
        row0 = dataset.row(0)
        row2 = dataset.row(2)
        self.assertEqual(risk_index(row0, None), 27.0)
        self.assertIsInstance(risk_index(row0, None), float)
        self.assertIs(compare_temp(row0, None), True)
        self.assertIsNone(risk_index(row2, None))

    def test_zero_rows_has_structured_empty_result_and_ledger(self):
        plan, _ = load_sample_assets()
        with open(os.path.join(SAMPLES, "zero_rows_data.json"), encoding="utf-8") as handle:
            zero_dataset = load_dataset(json.load(handle))
        _, _, compiled, interpreted = run_both(plan, zero_dataset, 4)
        self.assertEqual(compare_executions(compiled, interpreted)["differences"], [])
        self.assertEqual(compiled.payload["batch_count"], 0)
        self.assertEqual(compiled.payload["result"], [])
        self.assertEqual(compiled.payload["result_group_count"], 0)
        self.assertEqual(compiled.payload["ledger"], [])
        self.assertEqual(compiled.payload["group_by"], ["forest_block", "period"])
        self.assertTrue(all(value == 0 for value in compiled.payload["node_evaluations"].values()))

    def test_batch_size_equals_total_rows_and_tail_batch(self):
        plan, dataset = load_sample_assets()
        _, _, compiled, _ = run_both(plan, dataset, dataset.row_count)
        self.assertEqual(compiled.payload["batch_count"], 1)
        batch = compiled.payload["batches"][0]
        self.assertEqual(batch["batch_rows"], 10)
        self.assertEqual(batch["filtered_rows"], 7)
        self.assertTrue(batch["is_tail"])

    def test_multiple_batch_sizes_keep_tail_and_results_aligned(self):
        plan, dataset = load_sample_assets()
        for batch_size in (1, 2, 3, 5, 10, 11):
            _, _, compiled, interpreted = run_both(plan, dataset, batch_size)
            report = compare_executions(compiled, interpreted)
            self.assertTrue(report["ok"], (batch_size, report["differences"][:3]))
            batches = compiled.payload["batches"]
            self.assertEqual(sum(batch["batch_rows"] for batch in batches), 10)
            self.assertEqual(batches[-1]["batch_rows"], 10 % batch_size or batch_size)
            self.assertEqual(
                [batch["is_tail"] for batch in batches],
                [False] * (len(batches) - 1) + [True],
            )

    def test_missing_null_semantics_returns_e_plan(self):
        with open(
            os.path.join(SAMPLES, "missing_declaration_plan.json"), encoding="utf-8"
        ) as handle:
            raw = json.load(handle)
        with self.assertRaises(PlanError) as caught:
            load_plan(raw)
        self.assertEqual(caught.exception.code, "E_PLAN")
        self.assertIn("null_semantics", str(caught.exception))

    def test_missing_type_declaration_returns_e_plan(self):
        with open(
            os.path.join(SAMPLES, "missing_declaration_plan.json"), encoding="utf-8"
        ) as handle:
            raw = json.load(handle)
        raw["operators"][0]["predicate"]["null_semantics"] = "propagate"
        del raw["operators"][0]["predicate"]["data_type"]
        with self.assertRaises(PlanError) as caught:
            load_plan(raw)
        self.assertEqual(caught.exception.code, "E_PLAN")
        self.assertIn("data_type", str(caught.exception))

    def test_report_locates_batch_group_node_and_values(self):
        plan, dataset = load_sample_assets()
        _, _, compiled, interpreted = run_both(plan, dataset, 4)
        bad_payload = copy.deepcopy(compiled.payload)
        bad_payload["batches"][0]["groups"][0]["increments"]["agg_fire_total"][
            "value"
        ] += 1
        bad = ExecutionResult(
            path="injected_bad",
            payload=bad_payload,
            batch_traces=compiled.batch_traces,
            batch_counts=compiled.batch_counts,
            row_groups=compiled.row_groups,
        )
        report = compare_executions(bad, interpreted)
        self.assertFalse(report["ok"])
        located = [
            item
            for item in report["differences"]
            if item["field"] == "increments.agg_fire_total.value"
        ]
        self.assertTrue(located, report["differences"][:5])
        self.assertEqual(located[0]["batch_index"], 1)
        self.assertEqual(located[0]["group_key"], ["A", "P1"])
        self.assertEqual(located[0]["node_id"], "agg_fire_total")
        self.assertEqual(located[0]["compiled_value"], 4)
        self.assertEqual(located[0]["interpreted_value"], 3)


if __name__ == "__main__":
    unittest.main()
