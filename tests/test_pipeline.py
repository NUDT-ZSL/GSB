"""标准库 unittest：图算法、种子确定性、主样本裁决、跨族回滚与裁决分支。"""

import json
import tempfile
import unittest
from pathlib import Path

from parts_import.adjudicate import adjudicate
from parts_import.canonical import read_json
from parts_import.events import build_cross_family_events, build_event_bundle, build_main_events
from parts_import.graph import build_schema_graph_report
from parts_import.engine import run_pipeline
from parts_import.schema_loader import load_schema
from parts_import.snapshot_store import load_version_snapshot
from parts_import.validate import validate_deferred

REPO_ROOT = Path(__file__).resolve().parent.parent


class SchemaGraphTests(unittest.TestCase):
    def setUp(self):
        self.schema = load_schema()
        self.report = build_schema_graph_report(self.schema)

    def test_graph_has_cyclic_parts_fitments_scc_and_topo_first_catalog(self):
        order = self.report["flat_table_order"]
        self.assertLess(order.index("catalog_versions"), order.index("parts"))
        self.assertLess(order.index("catalog_versions"), order.index("fitments"))
        cyclic_tables = {t for group in self.report["cyclic_groups"] for t in group["tables"]}
        self.assertIn("parts", cyclic_tables)
        self.assertIn("fitments", cyclic_tables)
        self.assertTrue(self.report["commit_time_validation_order"])

    def test_event_stream_seed_deterministic(self):
        first = build_main_events(20261207)
        second = build_main_events(20261207)
        self.assertEqual(json.dumps(first, ensure_ascii=False, sort_keys=True),
                         json.dumps(second, ensure_ascii=False, sort_keys=True))
        scenarios = {event.get("scenario") for event in first}
        for required in ("cycle_chain", "orphan_dangling_part", "unique_duplicate_first",
                         "unique_duplicate_second", "catalog_update", "fitment_delete",
                         "immediate_unique_duplicate", "immediate_fk_missing_catalog"):
            self.assertIn(required, scenarios)
        seqs = [event["seq"] for event in first]
        self.assertEqual(seqs, list(range(1, len(first) + 1)))


class MainSamplePipelineTests(unittest.TestCase):
    def test_main_sample_partial_commit_and_clean_version1(self):
        schema = load_schema()
        bundle = build_event_bundle("main", 20261207)
        with tempfile.TemporaryDirectory(prefix="pi-main-") as tmp:
            run_dir = Path(tmp) / "run_main"
            summary = run_pipeline(run_dir, schema, bundle)
            self.assertTrue(summary["diary_chain_valid"])
            self.assertEqual(summary["current_version"], 2)

            decision = read_json(run_dir / "adjudication.json")
            self.assertEqual(decision["verdict"], "PARTIAL_COMMIT")
            self.assertEqual(decision["rollback_families"], ["F-BAD"])
            affected = {item["record_id"] for item in decision["affected_record_ids"]}
            self.assertIn("FT-ORPHAN", affected)
            self.assertIn("FT-CYC-A", affected)
            self.assertIn("FT-DUP-2", affected)

            report = read_json(run_dir / "validation_report.json")
            self.assertEqual(report["summary"]["orphan_count"], 1)
            self.assertEqual(report["summary"]["unique_conflict_count"], 1)
            self.assertEqual(report["summary"]["conflict_cycle_group_count"], 1)
            self.assertEqual(report["summary"]["immediate_rejection_count"], 2)

            v1 = load_version_snapshot(run_dir, 1)
            self.assertNotIn("F-BAD", {row.get("family_id") for row in v1["tables"]["parts"]["rows"]})
            recheck = validate_deferred(schema, v1)
            self.assertEqual(recheck["orphans"], [])
            self.assertEqual(recheck["unique_conflicts"], [])
            self.assertFalse([g for g in recheck["cycle_groups"] if g["is_conflict"]])

            v2 = load_version_snapshot(run_dir, 2)
            v1_fit = {row["fitment_id"] for row in v1["tables"]["fitments"]["rows"]}
            v2_fit = {row["fitment_id"] for row in v2["tables"]["fitments"]["rows"]}
            self.assertNotIn("FT-ENG-04", v1_fit)
            self.assertIn("FT-ENG-04", v2_fit)

            diary_lines = (run_dir / "check_diary.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(diary_lines), 30)


class CrossFamilyRollbackTests(unittest.TestCase):
    def test_cross_family_full_rollback_consumes_no_version(self):
        schema = load_schema()
        bundle = build_event_bundle("cross-rollback", 20261207)
        with tempfile.TemporaryDirectory(prefix="pi-cross-") as tmp:
            run_dir = Path(tmp) / "run_cross"
            summary = run_pipeline(run_dir, schema, bundle)
            self.assertEqual(summary["current_version"], 0)
            decision = read_json(run_dir / "adjudication.json")
            self.assertEqual(decision["verdict"], "FULL_ROLLBACK")
            pre = read_json(run_dir / "pre_txn_snapshot.json")
            post = read_json(run_dir / "post_rollback_snapshot.json")
            self.assertEqual(pre["content_hash"], post["content_hash"])
            for table in schema["tables"]:
                self.assertEqual(post["table_row_counts"][table["name"]], 0)
            index = read_json(run_dir / "snapshots" / "index.json")
            self.assertEqual(index["versions"], [])


class AdjudicationBranchTests(unittest.TestCase):
    def _snapshot(self):
        def table(rows):
            return {
                "columns": ["part_id", "family_id", "catalog_code", "name",
                            "catalog_version_id", "primary_fitment_id", "status"],
                "primary_key": "part_id",
                "rows": rows,
                "row_hashes": ["h"] * len(rows),
            }

        def fit_table(rows):
            return {
                "columns": ["fitment_id", "family_id", "part_id", "vehicle_model", "year_range",
                            "relation_type", "related_fitment_id", "catalog_version_id"],
                "primary_key": "fitment_id",
                "rows": rows,
                "row_hashes": ["h"] * len(rows),
            }
        return {
            "schema_name": "repair_parts_catalog",
            "tables": {
                "catalog_versions": {"columns": ["version_id", "edition", "released_on", "change_note"],
                                     "primary_key": "version_id", "rows": [
                                         {"version_id": "CV-1", "edition": "e", "released_on": "", "change_note": ""}],
                                     "row_hashes": ["h"]},
                "parts": table([
                    {"part_id": "P-A1", "family_id": "F-A", "catalog_code": "A1", "name": "a",
                     "catalog_version_id": "CV-1", "primary_fitment_id": None, "status": "active"},
                ]),
                "fitments": fit_table([
                    {"fitment_id": "FT-BAD", "family_id": "F-A", "part_id": "P-GHOST",
                     "vehicle_model": "m1", "year_range": "", "relation_type": "OE",
                     "related_fitment_id": None, "catalog_version_id": "CV-1"},
                    {"fitment_id": "FT-CLEAN", "family_id": "F-B", "part_id": "P-GHOST",
                     "vehicle_model": "m2", "year_range": "", "relation_type": "OE",
                     "related_fitment_id": None, "catalog_version_id": "CV-1"},
                ]),
            },
        }

    def test_orphan_key_referenced_by_clean_record_forces_full_rollback(self):
        schema = load_schema()
        snapshot = self._snapshot()
        report = {
            "orphans": [
                {
                    "orphan_id": "ORP-001", "missing_key": "P-GHOST",
                    "field_path": "fitments.part_id -> parts.part_id",
                    "constraint": "fk_fitments_part",
                    "source_table": "fitments", "source_record_id": "FT-BAD",
                    "source_family_id": "F-A",
                }
            ],
            "cycle_groups": [],
            "unique_conflicts": [],
            "summary": {},
        }
        decision = adjudicate(schema, snapshot, report)
        self.assertEqual(decision["verdict"], "FULL_ROLLBACK")
        codes = {reason["code"] for reason in decision["reasons"]}
        self.assertIn("orphan_referenced_by_clean_record", codes)

    def test_single_family_isolated_conflict_partial(self):
        schema = load_schema()
        snapshot = self._snapshot()
        # 移除干净族引用者，仅保留 F-A 内的孤儿。
        snapshot["tables"]["fitments"]["rows"] = snapshot["tables"]["fitments"]["rows"][:1]
        report = {
            "orphans": [
                {
                    "orphan_id": "ORP-001", "missing_key": "P-GHOST",
                    "field_path": "fitments.part_id -> parts.part_id",
                    "constraint": "fk_fitments_part",
                    "source_table": "fitments", "source_record_id": "FT-BAD",
                    "source_family_id": "F-A",
                }
            ],
            "cycle_groups": [],
            "unique_conflicts": [],
            "summary": {},
        }
        decision = adjudicate(schema, snapshot, report)
        self.assertEqual(decision["verdict"], "PARTIAL_COMMIT")
        self.assertEqual(decision["rollback_families"], ["F-A"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
