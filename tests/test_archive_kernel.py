from __future__ import annotations

import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from archive_kernel.benchmark import (
    build_full_baseline,
    compare_kernels,
    compare_restart,
    normalization_audit,
)
from archive_kernel.cli import build_demo_report
from archive_kernel.engine import ArchiveKernel, version_relation
from archive_kernel.models import (
    STATUS_EFFECTIVE,
    STATUS_PENDING_MANUAL,
    STATUS_REPLACED,
    STATUS_WITHDRAWN,
    NormalizedMaterial,
    SourceRef,
    canonical_content_digest,
)
from archive_kernel.normalizer import normalize_declaration_files
from archive_kernel.sample_data import (
    declaration_paths,
    generate_sample_set,
    load_content_manifest,
    load_events,
)
from archive_kernel.storage import SQLiteStore


def _material(
    material_id: str,
    *,
    version_no: int = 1,
    formed_at: str = "2026-01-01T00:00:00Z",
    material_type: str = "evidence",
    stage: str = "first_instance",
    case_no: str = "C-X",
    predecessor: str | None = None,
    security: str = "internal",
    digest: str | None = None,
) -> NormalizedMaterial:
    return NormalizedMaterial(
        material_id=material_id,
        case_no=case_no,
        trial_stage=stage,
        material_type=material_type,
        security_level=security,
        formed_at=formed_at,
        version_no=version_no,
        content_digest=digest or canonical_content_digest(f"sha256:{material_id}"),
        parties=("测试当事人",),
        source_schema_version="v1",
        source_ref=SourceRef("memory.json", 1, "$.records[0].id", "$.records[0]"),
        declared_predecessor_id=predecessor,
    )


class SampleFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls._tmp.name) / "sample"
        generate_sample_set(cls.data_dir)
        cls.normalization = normalize_declaration_files(
            declaration_paths(cls.data_dir)
        )
        cls.events = load_events(cls.data_dir / "events.json")
        cls.content_manifest = load_content_manifest(
            cls.data_dir / "content_manifest.json"
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()


class NormalizationTests(SampleFixture):
    def test_three_schema_versions_map_to_one_model(self) -> None:
        result = self.normalization
        counts: dict[str, int] = {}
        for material in result.materials:
            counts[material.source_schema_version] = (
                counts.get(material.source_schema_version, 0) + 1
            )
            self.assertEqual(material.case_no, material.case_no.strip())
            self.assertGreaterEqual(material.source_ref.row, 1)
            self.assertTrue(material.source_ref.column)
            self.assertTrue(material.source_ref.json_path)
            self.assertTrue(material.source_ref.source_file)
            self.assertTrue(material.content_digest)
        self.assertEqual(counts, {"v1": 12, "v2": 4, "v3": 4})

    def test_rejections_are_locatable(self) -> None:
        self.assertEqual(len(self.normalization.rejections), 3)
        self.assertTrue(
            all(
                item["code"]
                and item["reason"]
                and item["source_ref"]["file"]
                and item["source_ref"]["row"] >= 1
                and item["source_ref"]["column"]
                for item in self.normalization.rejections
            )
        )
        missing_case = [
            item
            for item in self.normalization.rejections
            if "missing required field case_no" in item["reason"]
        ]
        self.assertEqual(len(missing_case), 1)
        self.assertTrue(
            missing_case[0]["source_ref"]["column"].endswith(".case_no")
        )

    def test_content_manifest_matches_declarations(self) -> None:
        audit = normalization_audit(
            self.normalization, self.content_manifest
        )
        self.assertTrue(audit["ok"])
        self.assertEqual(audit["missing_expected_count"], 0)
        self.assertEqual(
            audit["locatable_rejection_count"],
            audit["rejection_count"],
        )

    def test_nested_schema_fields_are_mapped(self) -> None:
        by_id = {
            item.material_id: item for item in self.normalization.materials
        }
        appeal = by_id["b-appeal-v1"]
        self.assertEqual(appeal.source_schema_version, "v2")
        self.assertEqual(appeal.trial_stage, "second_instance")
        self.assertEqual(appeal.parties, ("王五", "赵六"))
        self.assertTrue(appeal.content_digest.startswith("sha256:"))

        evidence = by_id["c-evidence-v2"]
        self.assertEqual(evidence.source_schema_version, "v3")
        self.assertEqual(evidence.declared_predecessor_id, "c-evidence-v1")
        self.assertEqual(evidence.parties, ("陈七", "周八"))
        self.assertIn("dossiers[0].documents[", evidence.source_ref.json_path)


class VersionAndEventTests(SampleFixture):
    def test_partial_order_and_manual_conflict(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        key = ("C-2026-004", "first_instance", "evidence")
        conclusion = kernel.type_results[key]
        self.assertEqual(conclusion.state, "conflict")
        self.assertFalse(conclusion.complete)
        self.assertEqual(
            conclusion.active_candidate_ids,
            ["d-evidence-v1", "d-evidence-v2"],
        )
        self.assertIsNone(kernel.case_results[
            ("C-2026-004", "first_instance")
        ]["evidence_by_material_type"]["evidence"])

    def test_joint_partial_order_detects_time_or_version_ambiguity(self) -> None:
        left = _material(
            "same-time-v1",
            version_no=1,
            formed_at="2026-01-01T00:00:00Z",
        )
        right = _material(
            "same-time-v2",
            version_no=2,
            formed_at="2026-01-01T00:00:00Z",
        )
        self.assertEqual(version_relation(left, right), "indeterminate")
        newer_version_older_time = _material(
            "rollback",
            version_no=2,
            formed_at="2025-12-31T00:00:00Z",
        )
        self.assertEqual(
            version_relation(newer_version_older_time, left),
            "indeterminate",
        )
        ordered = _material(
            "ordered",
            version_no=2,
            formed_at="2026-02-01T00:00:00Z",
        )
        self.assertEqual(version_relation(ordered, left), "after")

    def test_replace_withdraw_and_active_version_state(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        self.assertEqual(
            kernel.states["a-complaint-v1"].status, STATUS_REPLACED
        )
        self.assertEqual(
            kernel.states["a-complaint-v2"].status, STATUS_EFFECTIVE
        )
        self.assertEqual(
            kernel.states["a-service-v1"].status, STATUS_WITHDRAWN
        )
        complaint = kernel.search(
            case_no="C-2026-001", material_type="complaint"
        )
        self.assertEqual(complaint["hit_count"], 1)
        self.assertEqual(
            complaint["hits"][0]["material_id"], "a-complaint-v2"
        )
        self.assertEqual(
            complaint["hits"][0]["trace_chain"],
            ["a-complaint-v2", "a-complaint-v1"],
        )
        service = kernel.search(
            case_no="C-2026-001", material_type="service_proof"
        )
        self.assertEqual(service["hit_count"], 0)

    def test_retrial_append_is_chained_and_recomputed(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events[:7])
        before_revisions = {
            key: item.revision
            for key, item in kernel.type_results.items()
        }
        before_case_revisions = {
            key: item["revision"]
            for key, item in kernel.case_results.items()
        }
        kernel.process_events(self.events[7:])
        key = ("C-2026-003", "retrial", "evidence")
        conclusion = kernel.type_results[key]
        self.assertEqual(conclusion.effective["material_id"], "c-evidence-v2")
        self.assertEqual(
            conclusion.effective["trace_chain"],
            ["c-evidence-v2", "c-evidence-v1"],
        )
        for other_key, revision in before_revisions.items():
            if other_key != key:
                self.assertEqual(
                    kernel.type_results[other_key].revision,
                    revision,
                    msg=f"unaffected type was recomputed: {other_key}",
                )
        for scope, revision in before_case_revisions.items():
            if scope != ("C-2026-003", "retrial"):
                self.assertEqual(
                    kernel.case_results[scope]["revision"], revision
                )

    def test_required_withdrawal_does_not_fall_back_to_replaced_version(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        withdraw = {
            "event_id": "ev-withdraw-active",
            "event_type": "withdraw",
            "logical_time": "2026-04-10T09:00:00Z",
            "sequence": 90,
            "case_no": "C-2026-001",
            "trial_stage": "first_instance",
            "material_type": "complaint",
            "material_id": "a-complaint-v2",
        }
        result = kernel.process_events([withdraw])[0]
        self.assertEqual(result["status"], "applied")
        case = kernel.case_results[("C-2026-001", "first_instance")]
        self.assertFalse(case["complete"])
        self.assertIn("complaint", case["missing_material_types"])
        self.assertEqual(
            kernel.states["a-complaint-v1"].status, STATUS_REPLACED
        )
        self.assertEqual(kernel.search(
            case_no="C-2026-001", material_type="complaint"
        )["hit_count"], 0)


class SearchAndCompletenessTests(SampleFixture):
    def test_clearance_blocks_search_and_completeness(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        internal = kernel.search(
            case_no="C-2026-002",
            party="王五",
            material_type="judgment",
            clearance="internal",
        )
        secret = kernel.search(
            case_no="C-2026-002",
            party="王五",
            material_type="judgment",
            clearance="confidential",
        )
        self.assertEqual(internal["hit_count"], 0)
        self.assertEqual(secret["hit_count"], 1)
        self.assertEqual(
            secret["hits"][0]["source_schema_version"], "v2"
        )
        self.assertEqual(secret["hits"][0]["schema_version"], "v2")

        case = kernel.case_results[("C-2026-002", "second_instance")]
        self.assertFalse(case["complete"])
        self.assertEqual(case["missing_material_types"], [])
        self.assertEqual(
            case["blocked_material_types"],
            ["judgment"],
        )
        self.assertEqual(
            case["blocked_material_details"][0]["material_type"],
            "judgment",
        )

    def test_search_party_normalization_and_effective_only(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        result = kernel.search(
            case_no=" C-2026-001 ",
            party="  张三 ",
            material_type="complaint",
        )
        self.assertEqual(result["hit_count"], 1)
        self.assertEqual(
            result["hits"][0]["material_id"], "a-complaint-v2"
        )
        self.assertNotEqual(
            result["hits"][0]["material_id"], "a-complaint-v1"
        )
        all_hits = kernel.search(case_no="C-2026-001")
        ids = {item["material_id"] for item in all_hits["hits"]}
        self.assertNotIn("a-service-v1", ids)
        self.assertNotIn("a-complaint-v1", ids)
        self.assertNotIn("a-judgment-v1", ids)

    def test_completeness_evidence_uses_digest(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        case = kernel.case_results[("C-2026-001", "first_instance")]
        self.assertTrue(case["complete"])
        evidence = case["evidence_by_material_type"]["judgment"]
        self.assertEqual(evidence["material_id"], "a-judgment-v2")
        self.assertTrue(
            evidence["content_digest"].startswith("sha256:")
        )
        self.assertEqual(
            case["missing_material_types"], []
        )
        self.assertEqual(case["blocked_material_types"], [])

    def test_retrial_missing_required_material(self) -> None:
        kernel = ArchiveKernel(self.normalization, clearance="internal")
        kernel.process_events(self.events)
        case = kernel.case_results[("C-2026-003", "retrial")]
        self.assertFalse(case["complete"])
        self.assertEqual(
            case["missing_material_types"], ["hearing_record"]
        )


class ChainErrorTests(unittest.TestCase):
    def test_cycle_reports_business_code(self) -> None:
        materials = [
            _material("m1", predecessor="m2"),
            _material("m2", predecessor="m1"),
        ]
        event = {
            "event_id": "cycle-event",
            "event_type": "archive",
            "logical_time": "2026-01-01T00:00:00Z",
            "sequence": 1,
            "material_ids": ["m1", "m2"],
        }
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            kernel = ArchiveKernel(materials, clearance="internal")
            results = kernel.process_events([event])
        self.assertEqual(results[0]["status"], "rejected")
        self.assertIn("E_VERSION_CHAIN", stderr.getvalue())
        self.assertTrue(
            any(item["code"] == "E_VERSION_CHAIN" for item in kernel.diagnostics)
        )

    def test_undeclared_chain_target_reports_business_code(self) -> None:
        materials = [_material("m1", predecessor="ghost")]
        event = {
            "event_id": "ghost-event",
            "event_type": "archive",
            "logical_time": "2026-01-01T00:00:00Z",
            "material_ids": ["m1"],
        }
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            kernel = ArchiveKernel(materials, clearance="internal")
            results = kernel.process_events([event])
        self.assertEqual(results[0]["status"], "rejected")
        self.assertIn("E_VERSION_CHAIN", stderr.getvalue())
        self.assertEqual(kernel.effective_versions(), [])

    def test_replace_to_undeclared_version_reports_business_code(self) -> None:
        materials = [_material("m1")]
        archive_event = {
            "event_id": "archive-m1",
            "event_type": "archive",
            "logical_time": "2026-01-01T00:00:00Z",
            "material_ids": ["m1"],
        }
        bad_event = {
            "event_id": "bad-replace",
            "event_type": "replace",
            "logical_time": "2026-01-02T00:00:00Z",
            "old_material_id": "m1",
            "new_material_id": "missing-version",
        }
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            kernel = ArchiveKernel(materials, clearance="internal")
            kernel.process_events([archive_event])
            results = kernel.process_events([bad_event])
        self.assertEqual(results[0]["status"], "rejected")
        self.assertIn("E_VERSION_CHAIN", stderr.getvalue())


class IncrementalAndPersistenceTests(SampleFixture):
    def test_incremental_matches_full_baseline(self) -> None:
        incremental = ArchiveKernel(
            self.normalization, clearance="internal"
        )
        incremental.process_events(self.events)
        baseline = build_full_baseline(
            self.normalization, self.events, clearance="internal"
        )
        report = compare_kernels(
            incremental,
            baseline,
            queries=[
                {
                    "case_no": "C-2026-001",
                    "party": "张三",
                    "material_type": "complaint",
                },
                {
                    "case_no": "C-2026-002",
                    "party": "王五",
                    "material_type": "judgment",
                },
            ],
            events=self.events,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(
            report["summary"]["type_difference_count"], 0
        )
        self.assertTrue(report["scope_audit"]["ok"])
        self.assertTrue(
            all(
                not item["differences"]
                for item in report["per_case_type"]
            )
        )

    def test_sqlite_restart_equivalence_and_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "archive.sqlite3")
            uninterrupted = ArchiveKernel(
                self.normalization, clearance="internal"
            )
            uninterrupted.process_events(self.events)

            store = SQLiteStore(db_path)
            store.reset()
            first = ArchiveKernel(
                self.normalization, storage=store, clearance="internal"
            )
            first.process_events(self.events[:4])
            store.close()

            store = SQLiteStore(db_path)
            resumed = ArchiveKernel(
                self.normalization, storage=store, clearance="internal"
            )
            resumed.process_events(self.events)
            duplicate_results = resumed.process_events(self.events)
            self.assertTrue(
                all(
                    item["status"] == "duplicate_ignored"
                    for item in duplicate_results
                )
            )
            self.assertEqual(len(resumed.processed_events), len(self.events))

            connection = sqlite3.connect(db_path)
            for table in (
                "materials",
                "material_states",
                "effective_versions",
                "version_chains",
                "type_conclusions",
                "case_conclusions",
                "processed_events",
            ):
                count = connection.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ).fetchone()[0]
                self.assertGreater(count, 0, msg=table)
            connection.close()
            store.close()

            self.assertTrue(compare_restart(uninterrupted, resumed)["ok"])

    def test_demo_report_is_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = str(Path(temp_dir) / "demo.sqlite3")
            report = build_demo_report(
                data_dir=str(self.data_dir),
                db_path=database,
                clearance="internal",
                reset_db=True,
                auto_generate=False,
            )
            self.assertTrue(report["consistency"]["ok"])
            self.assertTrue(
                report["consistency"]["restart_equivalence"]["ok"]
            )
            self.assertEqual(
                report["consistency"]["incremental_vs_full"]["summary"][
                    "type_difference_count"
                ],
                0,
            )
            self.assertTrue(
                report["consistency"]["incremental_vs_full"][
                    "per_case_type"
                ]
            )


if __name__ == "__main__":
    unittest.main()

