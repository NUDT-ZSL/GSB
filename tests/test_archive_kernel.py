from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from archive_kernel.accounting import ExchangeLedger
from archive_kernel.engine import (
    execute_full,
    execute_incremental,
    oracle_execute,
    validate_distributed_against_oracle,
)
from archive_kernel.generator import generate_dataset
from archive_kernel.model import Catalog, load_catalog
from archive_kernel.partitioning import PartitionManager
from archive_kernel.planner import build_plan
from archive_kernel.spec import load_spec
from archive_kernel.util import row_bytes


ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "archive_kernel.py"


def _read_json(path: Path) -> object:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class KernelAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="archive-kernel-tests-")
        cls.root = Path(cls.temp.name)
        cls.catalog_dir = cls.root / "catalog"
        cls.spec_path = cls.root / "query_spec.json"
        cls.manifest = generate_dataset(
            cls.catalog_dir,
            seed=20261129,
            nodes=8,
            spec_path=cls.spec_path,
        )
        cls.base_catalog, _selected, cls.loaded_manifest = load_catalog(
            cls.catalog_dir,
            version=0,
        )
        cls.spec = load_spec(cls.spec_path)
        cls.plan = build_plan(cls.base_catalog, cls.spec)
        cls.batches = [
            _read_json(cls.catalog_dir / entry["file"])
            for entry in cls.loaded_manifest["batches"]
        ]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_generator_is_deterministic(self) -> None:
        second_root = self.root / "deterministic-second"
        second = generate_dataset(
            second_root,
            seed=20261129,
            nodes=8,
            spec_path=second_root / "query_spec.json",
        )
        self.assertEqual(
            self.manifest["dataset_sha256"],
            second["dataset_sha256"],
        )
        self.assertEqual(self.manifest["batch_order"], second["batch_order"])
        for table_name in ("fonds", "cases", "files"):
            self.assertEqual(
                _read_json(self.catalog_dir / f"{table_name}.json"),
                _read_json(second_root / f"{table_name}.json"),
            )
        for batch_id in self.manifest["batch_order"]:
            self.assertEqual(
                (self.catalog_dir / "batches" / f"{batch_id}.json").read_bytes(),
                (second_root / "batches" / f"{batch_id}.json").read_bytes(),
            )

    def test_plan_distribution_matches_partition_function(self) -> None:
        for query_plan in self.plan.queries.values():
            for table_name, distribution in query_plan.distributions.items():
                manager = PartitionManager(
                    self.spec.nodes,
                    self.spec.partitioning,
                )
                expected_counts = {node: 0 for node in range(self.spec.nodes)}
                expected_bytes = {node: 0 for node in range(self.spec.nodes)}
                for row in self.base_catalog.table(table_name):
                    node = manager.initial_node(
                        table_name,
                        row,
                        query=query_plan.query.identifier,
                    )
                    expected_counts[node] += 1
                    expected_bytes[node] += row_bytes(row)
                self.assertEqual(
                    distribution["total_rows"],
                    len(self.base_catalog.table(table_name)),
                )
                for node_entry in distribution["nodes"]:
                    node = node_entry["node"]
                    self.assertEqual(node_entry["row_count"], expected_counts[node])
                    self.assertEqual(node_entry["bytes"], expected_bytes[node])

    def test_join_strategy_selection(self) -> None:
        q1 = self.plan.queries["q_case_count_by_fonds"]
        q2 = self.plan.queries["q_file_pages_by_year_retention"]
        self.assertEqual(q1.strategy, "broadcast")
        self.assertEqual(q1.broadcast_side, "left")
        self.assertEqual(q2.strategy, "hash_repartition")
        self.assertEqual(q2.join_columns, ("case_id",))

    def test_exchange_ledger_and_bottleneck_are_recomputable(self) -> None:
        ledger = ExchangeLedger()
        executions = execute_full(self.plan, self.base_catalog, ledger, "full")
        summary = ledger.summary(
            "full",
            query_ids=list(self.plan.queries),
            node_count=self.spec.nodes,
        )
        self.assertEqual(
            summary["total_exchange_bytes"],
            sum(event["row_bytes"] for event in ledger.events),
        )
        for event in ledger.events:
            self.assertEqual(row_bytes(event["payload"]), event["row_bytes"])
        self.assertTrue(summary["verification"]["consistent"])
        q2 = summary["queries"]["q_file_pages_by_year_retention"]
        hash_events = [
            event
            for event in ledger.events
            if event["mode"] == "hash_repartition"
        ]
        received: dict[int, int] = {}
        for event in hash_events:
            received[event["target_node"]] = (
                received.get(event["target_node"], 0) + event["row_bytes"]
            )
        self.assertEqual(q2["bottleneck"]["node"], max(received, key=received.get))
        self.assertAlmostEqual(
            q2["bottleneck"]["share"],
            max(received.values()) / sum(received.values()),
        )
        self.assertEqual(q2["repartition_units"], 16)
        self.assertEqual(q2["repartition_stage_count"], 2)
        self.assertTrue(
            validate_distributed_against_oracle(
                self.base_catalog,
                self.plan,
                executions,
            )["q_file_pages_by_year_retention"]["matches"]
        )

    def test_incremental_reuses_materialization_and_matches_full(self) -> None:
        baseline_ledger = ExchangeLedger()
        baseline = execute_full(
            self.plan,
            self.base_catalog,
            baseline_ledger,
            "baseline",
        )
        previous = dict(baseline)
        catalog = self.base_catalog.clone()
        for batch in self.batches:
            catalog.append_batch(batch)
            current_plan = build_plan(catalog, self.spec)
            version = f"v{batch['sequence']}"
            incremental_ledger = ExchangeLedger()
            incremental = execute_incremental(
                current_plan,
                catalog,
                incremental_ledger,
                version,
                previous,
                batch,
            )
            full_ledger = ExchangeLedger()
            full = execute_full(
                current_plan,
                catalog,
                full_ledger,
                f"full-{version}",
            )
            for query_id, execution in incremental.items():
                self.assertTrue(execution.affected_match)
                self.assertEqual(
                    execution.derived_affected,
                    execution.recomputed_nodes,
                )
                self.assertEqual(
                    sorted(execution.reused_nodes + execution.recomputed_nodes),
                    list(range(self.spec.nodes)),
                )
                for node in execution.reused_nodes:
                    self.assertEqual(
                        execution.partials[node],
                        previous[query_id].partials[node],
                    )
                self.assertEqual(
                    execution.result,
                    full[query_id].result,
                )
                self.assertEqual(
                    execution.result,
                    oracle_execute(catalog, current_plan.queries[query_id].query),
                )
            incremental_summary = incremental_ledger.summary(
                version,
                query_ids=list(current_plan.queries),
                node_count=self.spec.nodes,
            )
            full_summary = full_ledger.summary(
                f"full-{version}",
                query_ids=list(current_plan.queries),
                node_count=self.spec.nodes,
            )
            self.assertLess(
                incremental_summary["queries"][
                    "q_file_pages_by_year_retention"
                ]["repartition_units"],
                full_summary["queries"][
                    "q_file_pages_by_year_retention"
                ]["repartition_units"],
            )
            previous = dict(incremental)

    def test_normalization_collapses_type_variants(self) -> None:
        catalog = Catalog(
            {
                "fonds": [
                    {
                        "fonds_no": "F001",
                        "fonds_name": "测试全宗",
                        "category": "测试",
                        "established_year": 2000,
                    }
                ],
                "cases": [
                    {
                        "case_id": "C001",
                        "fonds_no": "F001",
                        "case_no": "1",
                        "title": "整数年度",
                        "year": 2020,
                        "retention_period": 30,
                    },
                    {
                        "case_id": "C002",
                        "fonds_no": "F001",
                        "case_no": "2",
                        "title": "字符串年度",
                        "year": "2020",
                        "retention_period": "30年",
                    },
                    {
                        "case_id": "C003",
                        "fonds_no": "F001",
                        "case_no": "3",
                        "title": "空值",
                        "year": None,
                        "retention_period": None,
                    },
                ],
                "files": [
                    {
                        "file_id": "D001",
                        "case_id": "C001",
                        "file_no": "1-1",
                        "pages": 10,
                        "media_type": "扫描图像",
                    },
                    {
                        "file_id": "D002",
                        "case_id": "C002",
                        "file_no": "2-1",
                        "pages": 20,
                        "media_type": "扫描图像",
                    },
                    {
                        "file_id": "D003",
                        "case_id": "C003",
                        "file_no": "3-1",
                        "pages": 30,
                        "media_type": "扫描图像",
                    },
                ],
            }
        )
        catalog.validate()
        result = oracle_execute(
            catalog,
            self.spec.queries[1],
        )
        buckets = {
            (row["year"], row["retention_period"]): row
            for row in result
        }
        combined = buckets[("2020", "30年")]
        self.assertEqual(combined["file_count"], 2)
        self.assertEqual(combined["file_pages"], 30)
        unknown = buckets[("UNKNOWN_YEAR", "UNKNOWN_RETENTION")]
        self.assertEqual(unknown["file_pages"], 30)


class ErrorPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="archive-kernel-errors-")
        cls.root = Path(cls.temp.name)
        cls.catalog_dir = cls.root / "catalog"
        cls.spec_path = cls.root / "query_spec.json"
        cls.manifest = generate_dataset(
            cls.catalog_dir,
            seed=7,
            nodes=8,
            spec_path=cls.spec_path,
        )
        cls.spec = _read_json(cls.spec_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def _run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ENTRYPOINT), *arguments],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_missing_column_has_query_and_field(self) -> None:
        spec = json.loads(json.dumps(self.spec))
        spec["queries"][1]["group_by"][0]["expr"] = "c.no_such_column"
        bad_spec = self.root / "bad-column.json"
        bad_spec.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        output = self.root / "bad-column-output"
        result = self._run(
            "analyze",
            "--data",
            str(self.catalog_dir),
            "--spec",
            str(bad_spec),
            "--out",
            str(output),
        )
        self.assertNotEqual(result.returncode, 0)
        payload = json.loads(result.stderr)
        self.assertEqual(payload["error"]["code"], "E_SPEC_COLUMN")
        self.assertEqual(
            payload["error"]["query"],
            "q_file_pages_by_year_retention",
        )
        self.assertIn("group_by[0].expr", payload["error"]["field"])
        self.assertFalse((output / "report.json").exists())

    def test_missing_table_has_query_and_field(self) -> None:
        spec = json.loads(json.dumps(self.spec))
        spec["queries"][0]["joins"][0]["table"] = "missing"
        spec["queries"][0]["joins"][0]["alias"] = "m"
        spec["queries"][0]["joins"][0]["on"] = [
            {"left": "f.fonds_no", "right": "m.fonds_no"}
        ]
        bad_spec = self.root / "bad-table.json"
        bad_spec.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        result = self._run(
            "analyze",
            "--data",
            str(self.catalog_dir),
            "--spec",
            str(bad_spec),
            "--out",
            str(self.root / "bad-table-output"),
        )
        self.assertNotEqual(result.returncode, 0)
        payload = json.loads(result.stderr)
        self.assertEqual(payload["error"]["code"], "E_SPEC_TABLE")
        self.assertEqual(payload["error"]["query"], "q_case_count_by_fonds")
        self.assertEqual(payload["error"]["field"], "joins[0].table")

    def test_partition_overflow(self) -> None:
        spec = json.loads(json.dumps(self.spec))
        spec["nodes"] = 4
        bad_spec = self.root / "overflow.json"
        bad_spec.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        result = self._run(
            "analyze",
            "--data",
            str(self.catalog_dir),
            "--spec",
            str(bad_spec),
            "--out",
            str(self.root / "overflow-output"),
        )
        self.assertNotEqual(result.returncode, 0)
        payload = json.loads(result.stderr)
        self.assertEqual(payload["error"]["code"], "E_PARTITION_OVERFLOW")
        self.assertEqual(payload["error"]["query"], "q_case_count_by_fonds")
        self.assertEqual(payload["error"]["field"], "fonds.fonds_no")

    def test_invalid_batch_fonds(self) -> None:
        invalid_batch = self.catalog_dir / "errors" / "invalid_fonds_batch.json"
        result = self._run(
            "validate-batch",
            "--data",
            str(self.catalog_dir),
            "--batch",
            str(invalid_batch),
        )
        self.assertNotEqual(result.returncode, 0)
        payload = json.loads(result.stderr)
        self.assertEqual(payload["error"]["code"], "E_BATCH_FONDS")
        self.assertEqual(payload["error"]["query"], "batch:invalid-fonds-batch")
        self.assertIn("fonds_no", payload["error"]["field"])


if __name__ == "__main__":
    unittest.main()
