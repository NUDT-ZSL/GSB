"""内核单元测试：解析校验、分裂/借用/合并、叶链查询、参考对账、停止规则与确定性。"""

from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ferrybtree.btree import BPlusTree, BTreeConfig
from ferrybtree.compare import compare_structures
from ferrybtree.generator import generate_samples
from ferrybtree.manual_cases import run_manual_suite
from ferrybtree.model import parse_event_stream
from ferrybtree.pipeline import run_pipeline
from ferrybtree.reference import ReferenceBTree

WORKSPACE = Path(__file__).resolve().parent.parent


def make_trees(leaf_cap=4, internal_cap=4, fill=0.5, prefix_main="T"):
    config = BTreeConfig(
        leaf_capacity=leaf_cap,
        internal_capacity=internal_cap,
        fill_factor=fill,
        id_prefix=prefix_main,
    )
    main_tree = BPlusTree(config)
    ref_tree = ReferenceBTree(
        BTreeConfig(
            leaf_capacity=leaf_cap,
            internal_capacity=internal_cap,
            fill_factor=fill,
            id_prefix="R",
        )
    )
    return main_tree, ref_tree


class ParseValidationTests(unittest.TestCase):
    def test_error_list_carries_line_numbers_and_excludes_bad_rows(self):
        stream = "\n".join(
            [
                json.dumps(
                    {"serial": "S1", "voyage_id": "V01", "dock_id": "D1",
                     "logic_time": 100, "ticket_type": "ADULT", "status": "VERIFIED"}
                ),
                json.dumps(
                    {"serial": "S1", "voyage_id": "V02", "dock_id": "D1",
                     "logic_time": 200, "ticket_type": "ADULT", "status": "VERIFIED"}
                ),
                json.dumps(
                    {"serial": "S2", "voyage_id": "", "dock_id": "D1",
                     "logic_time": 300, "ticket_type": "ADULT", "status": "VERIFIED"}
                ),
                json.dumps(
                    {"serial": "S3", "voyage_id": "V01", "dock_id": "D1",
                     "logic_time": 100, "ticket_type": "ADULT", "status": "VERIFIED"}
                ),
            ]
            + [""]
        )
        result = parse_event_stream(stream)
        codes = {(error["line_no"], error["code"]) for error in result["errors"]}
        self.assertIn((2, "DUPLICATE_SERIAL"), codes)
        self.assertIn((3, "MISSING_VOYAGE"), codes)
        self.assertIn((4, "DUPLICATE_KEY"), codes)
        self.assertEqual(result["accepted_count"], 1)
        self.assertEqual(result["records"][0].serial, "S1")


class SplitMergeBranchTests(unittest.TestCase):
    def test_page_full_split_and_root_height(self):
        tree, ref = make_trees(leaf_cap=4, internal_cap=4)
        events = []
        for minute in (10, 20, 30, 40):
            events.extend(tree.insert(("V07", minute), f"Q{minute}"))
            ref.insert(("V07", minute), f"Q{minute}")
        self.assertEqual(tree.height(), 1)
        split_events = tree.insert(("V07", 50), "Q50")
        ref.insert(("V07", 50), "Q50")
        kinds = [event["event"] for event in split_events]
        self.assertIn("leaf_split", kinds)
        self.assertIn("root_split", kinds)
        self.assertEqual(tree.height(), 2)
        report = tree.validate()
        self.assertTrue(report["ok"], report["violations"])
        self.assertTrue(compare_structures(tree, ref)["equal"])
        leaf_pages = [page.key_json() for page in tree.iter_leaf_chain()]
        self.assertEqual(
            leaf_pages,
            [
                [["V07", 10], ["V07", 20], ["V07", 30]],
                [["V07", 40], ["V07", 50]],
            ],
        )

    def test_left_borrow_then_left_merge_and_root_collapse(self):
        tree, ref = make_trees(leaf_cap=4, internal_cap=4, prefix_main="B")
        for minute in range(1, 7):
            tree.insert(("V09", minute), f"B{minute:02d}")
            ref.insert(("V09", minute), f"B{minute:02d}")
        self.assertTrue(tree.delete(("V09", 4))["found"])
        self.assertTrue(ref.delete(("V09", 4)))
        delete5 = tree.delete(("V09", 5))
        ref.delete(("V09", 5))
        borrow = [e for e in delete5["events"] if e["event"] == "leaf_borrow"]
        self.assertEqual(len(borrow), 1)
        self.assertEqual(borrow[0]["direction"], "left_sibling")
        self.assertEqual(borrow[0]["moved_key"], ["V09", 3])
        self.assertEqual(
            borrow[0]["parent_separator_change"],
            {"index": 0, "before": ["V09", 4], "after": ["V09", 3]},
        )
        delete6 = tree.delete(("V09", 6))
        ref.delete(("V09", 6))
        kinds = [event["event"] for event in delete6["events"]]
        self.assertIn("leaf_merge", kinds)
        self.assertIn("root_collapse", kinds)
        self.assertEqual(tree.height(), 1)
        self.assertEqual(tree.root, "B0001")
        self.assertEqual(
            [page.key_json() for page in tree.iter_leaf_chain()],
            [[["V09", 1], ["V09", 2], ["V09", 3]]],
        )
        self.assertTrue(tree.validate()["ok"])
        self.assertTrue(compare_structures(tree, ref)["equal"])

    def test_manual_sample_suite_all_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = run_manual_suite(WORKSPACE, Path(tmp) / "manual.json")
        self.assertTrue(report["all_passed"], json.dumps(report["cases"], ensure_ascii=False)[:2000])
        self.assertEqual(report["case_count"], 4)


class RandomizedDifferentialTests(unittest.TestCase):
    def test_random_insert_delete_query_matches_reference_and_oracle(self):
        for seed in range(10):
            rng = random.Random(7000 + seed)
            leaf_cap = rng.choice([3, 4, 5, 6])
            internal_cap = rng.choice([3, 4, 5])
            fill = rng.choice([0.4, 0.5, 0.6])
            config = BTreeConfig(
                leaf_capacity=leaf_cap,
                internal_capacity=internal_cap,
                fill_factor=fill,
                id_prefix="T",
            )
            tree = BPlusTree(config)
            ref = ReferenceBTree(
                BTreeConfig(
                    leaf_capacity=leaf_cap,
                    internal_capacity=internal_cap,
                    fill_factor=fill,
                    id_prefix="R",
                )
            )

            voyage_times: dict[str, set[int]] = {f"V{i:02d}": set() for i in range(1, 5)}
            keys: list[tuple[str, int]] = []
            for _ in range(140):
                voyage = f"V{rng.randint(1, 4):02d}"
                minute = rng.randint(1, 500)
                while minute in voyage_times[voyage]:
                    minute = rng.randint(1, 500)
                voyage_times[voyage].add(minute)
                keys.append((voyage, minute))
            rng.shuffle(keys)
            oracle: dict[tuple[str, int], str] = {}
            for index, key in enumerate(keys):
                serial = f"R{seed}_{index:04d}"
                tree.insert(key, serial)
                ref.insert(key, serial)
                oracle[key] = serial
                self.assertTrue(tree.validate()["ok"], f"seed {seed} insert {index}")
                self.assertTrue(compare_structures(tree, ref)["equal"], f"seed {seed} insert {index}")

            live_keys = list(oracle.keys())
            rng.shuffle(live_keys)
            for key in live_keys[:45]:
                self.assertTrue(tree.delete(key)["found"])
                self.assertTrue(ref.delete(key))
                oracle.pop(key)
                report = tree.validate()
                self.assertTrue(report["ok"], f"seed {seed} delete {key}: {report['violations'][:2]}")
                self.assertTrue(compare_structures(tree, ref)["equal"], f"seed {seed} delete {key}")

            for _ in range(25):
                voyage = rng.choice(list(voyage_times.keys()))
                times = sorted(voyage_times[voyage])
                low = rng.choice(times)
                high = rng.choice(times)
                time_from, time_to = sorted((low, high))
                query = tree.range_query(voyage, time_from, time_to)
                ref_query = ref.range_query(voyage, time_from, time_to)
                expected = [
                    (key, serial)
                    for key, serial in sorted(oracle.items())
                    if (voyage, time_from) <= key <= (voyage, time_to)
                ]
                actual = [(tuple(hit["key"]), hit["serial"]) for hit in query["hits"]]
                self.assertEqual(actual, expected, f"seed {seed} query {voyage} {time_from}-{time_to}")
                self.assertEqual(
                    [hit["serial"] for hit in query["hits"]],
                    ref_query["hit_serials"],
                    f"seed {seed} ref query mismatch",
                )


class ValidationAndStopTests(unittest.TestCase):
    def test_reference_compare_detects_divergence(self):
        tree, ref = make_trees()
        for minute in range(1, 7):
            tree.insert(("V01", minute), f"S{minute}")
            ref.insert(("V01", minute), f"S{minute}")
        tree.delete(("V01", 3))
        comparison = compare_structures(tree, ref)
        self.assertFalse(comparison["equal"])
        self.assertTrue(comparison["differences"])

    def test_validator_reports_order_and_chain_violations(self):
        tree, _ = make_trees()
        for minute in range(1, 9):
            tree.insert(("V01", minute), f"S{minute}")
        report = tree.validate()
        self.assertTrue(report["ok"])

        leaf = tree.pages[tree.leaf_head]
        leaf.keys[0], leaf.keys[1] = leaf.keys[1], leaf.keys[0]
        report = tree.validate()
        self.assertFalse(report["ok"])
        types = {violation["violation_type"] for violation in report["violations"]}
        self.assertTrue({"KEY_ORDER_VIOLATION", "DUPLICATE_KEY"} & types)
        self.assertIn(leaf.pid, report["abnormal_nodes"])
        for violation in report["violations"]:
            self.assertIn("node_page", violation)
            self.assertIn("violation_type", violation)

        tree2, _ = make_trees()
        for minute in range(1, 9):
            tree2.insert(("V01", minute), f"S{minute}")
        head = tree2.pages[tree2.leaf_head]
        head.next_leaf = None
        report2 = tree2.validate()
        self.assertFalse(report2["ok"])
        self.assertIn("LEAF_CHAIN_MISMATCH", {v["violation_type"] for v in report2["violations"]})

    def test_pipeline_stops_at_first_validation_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            generate_samples(tmp_path, seed=12345)

            class CorruptTree(BPlusTree):
                def validate(self):
                    return {
                        "ok": False,
                        "violation_count": 1,
                        "violations": [
                            {
                                "node_page": "P0001",
                                "violation_type": "KEY_ORDER_VIOLATION",
                                "message": "注入的结构破坏",
                                "expected_range": {"requirement": "strict order"},
                            }
                        ],
                        "abnormal_nodes": ["P0001"],
                        "height": 1,
                        "leaf_depth": 0,
                        "page_count": 1,
                        "leaf_count": 1,
                        "key_count": 1,
                        "leaf_chain": ["P0001"],
                        "dfs_leaf_order": ["P0001"],
                    }

            with mock.patch("ferrybtree.pipeline.BPlusTree", CorruptTree):
                summary = run_pipeline(tmp_path, seed=12345, out_dirname="output", echo=None)
            self.assertEqual(summary["status"], "STOPPED_VALIDATION_FAILURE")
            self.assertEqual(summary["validation"]["first_failure_op_seq"], 1)
            self.assertEqual(summary["operations"]["total_executed"], 1)
            report = json.loads((tmp_path / "output" / "validation_report.json").read_text(encoding="utf-8"))
            self.assertFalse(report["all_operations_valid"])
            self.assertEqual(report["first_failure"]["first_failed_op_seq"], 1)
            self.assertEqual(report["first_failure"]["abnormal_nodes"], ["P0001"])
            trace_lines = (tmp_path / "output" / "operation_trace.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(trace_lines), 1)


class DeterminismTests(unittest.TestCase):
    def test_same_seed_produces_identical_samples(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            generate_samples(Path(first), seed=999)
            generate_samples(Path(second), seed=999)
            for name in ("samples/ticket_events.jsonl", "samples/operation_script.json",
                         "samples/generation_meta.json"):
                self.assertEqual(
                    (Path(first) / name).read_bytes(),
                    (Path(second) / name).read_bytes(),
                    name,
                )

    def test_embedded_defect_lines_are_exactly_reported_errors(self):
        from ferrybtree.model import parse_event_file

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_samples(root, seed=20261207)
            result = parse_event_file(root / "samples" / "ticket_events.jsonl")
            lines = (root / "samples" / "ticket_events.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(result["error_count"], 6)
            codes = sorted(error["code"] for error in result["errors"])
            self.assertEqual(
                codes,
                ["DUPLICATE_KEY", "DUPLICATE_KEY", "DUPLICATE_SERIAL",
                 "DUPLICATE_SERIAL", "MISSING_VOYAGE", "MISSING_VOYAGE"],
            )
            for error in result["errors"]:
                marker = json.loads(lines[error["line_no"] - 1]).get("_defect")
                self.assertIsNotNone(marker, f"错误行 {error['line_no']} 缺少缺陷标记")
                self.assertTrue(
                    marker.startswith(error["code"]) or error["code"].startswith(marker.split("_")[0]),
                    f"行 {error['line_no']} 标记 {marker} 与错误码 {error['code']} 不匹配",
                )
            self.assertEqual(result["accepted_count"], 176)


if __name__ == "__main__":
    unittest.main(verbosity=2)
