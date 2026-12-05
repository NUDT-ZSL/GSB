from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tree_arbiter.crosscheck import compare_versions
from tree_arbiter.edgecases import run_builtin_edge_cases
from tree_arbiter.engine import AdjudicationEngine
from tree_arbiter.events import load_events
from tree_arbiter.generator import build_events, generate_fixtures
from tree_arbiter.model import Event, EventType, SessionState
from tree_arbiter.normalize import canonical_model_signature, load_configs
from tree_arbiter.pipeline import run_pipeline
from tree_arbiter.referee import ReferenceJudge, compare_engine_to_reference

ROOT = Path(__file__).resolve().parents[1]


class NormalizationTests(unittest.TestCase):
    def test_three_schema_configs_are_semantically_equivalent(self):
        configs = load_configs(ROOT / "configs")
        self.assertEqual([config.schema_version for config in configs], ["1.0.0", "2.1.0", "3.0.0"])
        signatures = [canonical_model_signature(config) for config in configs]
        self.assertEqual(signatures[0], signatures[1])
        self.assertEqual(signatures[1], signatures[2])
        for config in configs:
            self.assertEqual(len(config.sessions), 7)
            self.assertEqual(len(config.resource_index), 18)
            for session in config.sessions:
                self.assertGreater(session.lease_ms, session.warning_ms)
                self.assertEqual(
                    sorted(release.resource_id for release in session.releases),
                    sorted(resource.canonical_id for resource in session.resources),
                )


class EdgeRuleTests(unittest.TestCase):
    def test_builtin_edge_cases_all_pass(self):
        results = run_builtin_edge_cases()
        self.assertEqual(len(results), 7)
        for result in results:
            self.assertTrue(result.ok, msg=result.detail)
            self.assertIsNotNone(result.comparison)
            self.assertTrue(result.comparison.ok, msg=result.detail)

    def test_comparator_reports_first_mismatch(self):
        from tree_arbiter.edgecases import make_edge_config, make_session_config

        config = make_edge_config([make_session_config("EDGE-MUTATION", lease_ms=1_000)])
        events = [
            Event(seq=1, time_ms=0, type=EventType.RENEWAL, session_id="EDGE-MUTATION"),
            Event(seq=2, time_ms=1_000, type=EventType.RENEWAL, session_id="EDGE-MUTATION"),
        ]
        actual = AdjudicationEngine(config).run(events)
        reference = ReferenceJudge().replay(config, events)
        actual.sessions["EDGE-MUTATION"].state = SessionState.ACTIVE
        comparison = compare_engine_to_reference(actual, reference)
        self.assertFalse(comparison.ok)
        self.assertIsNotNone(comparison.first_mismatch)
        self.assertEqual(comparison.first_mismatch.session_id, "EDGE-MUTATION")
        self.assertEqual(comparison.first_mismatch.field, "final_state")


class GeneratedFixtureTests(unittest.TestCase):
    def test_event_generation_is_reproducible(self):
        first = build_events(20261206)
        second = build_events(20261206)
        self.assertEqual(
            [(event.seq, event.time_ms, event.type.value, event.session_id) for event in first],
            [(event.seq, event.time_ms, event.type.value, event.session_id) for event in second],
        )
        self.assertGreaterEqual(len(first), 60)
        types = {event.type.value for event in first}
        self.assertEqual(types, {"renewal", "chunk", "offline", "timeout"})

    def test_generated_stream_matches_reference_for_all_versions(self):
        events = build_events(20261206)
        for config in load_configs(ROOT / "configs"):
            actual = AdjudicationEngine(config).run(events)
            reference = ReferenceJudge().replay(config, events)
            comparison = compare_engine_to_reference(actual, reference)
            self.assertTrue(comparison.ok, msg=comparison.first_mismatch)

    def test_full_pipeline_is_byte_reproducible(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(ROOT / "configs", root / "configs")
            first = run_pipeline(root, seed=20261206)
            first_hashes = dict(first.report_hashes)
            summary_first = (root / "output" / "08_run_summary.txt").read_bytes()
            before_second = {
                path.name: path.read_bytes()
                for path in (root / "output").glob("*")
                if path.is_file()
            }
            second = run_pipeline(root, seed=20261206)
            second_hashes = dict(second.report_hashes)
            summary_second = (root / "output" / "08_run_summary.txt").read_bytes()
            self.assertTrue(first.ok)
            self.assertTrue(second.ok)
            self.assertEqual(first_hashes, second_hashes)
            self.assertEqual(summary_first, summary_second)
            for name, expected_bytes in before_second.items():
                self.assertEqual((root / "output" / name).read_bytes(), expected_bytes)

    def test_committed_generated_fixtures_load(self):
        events = load_events(ROOT / "data" / "events.json")
        document = json.loads((ROOT / "data" / "events.json").read_text(encoding="utf-8"))
        self.assertEqual(len(events), document["event_count"])
        self.assertEqual([event.seq for event in events], sorted(event.seq for event in events))


class CrossVersionTests(unittest.TestCase):
    def test_cross_version_report_has_no_semantic_mismatch(self):
        events = build_events(20261206)
        runs = []
        from tree_arbiter.crosscheck import VersionRun
        from tree_arbiter.residual import load_ledger, scan_residuals

        ledger = load_ledger(ROOT / "data" / "coordinator_occupancy_ledger.json")
        for label, config in zip(("v1", "v2", "v3"), load_configs(ROOT / "configs")):
            result = AdjudicationEngine(config).run(events)
            reference = ReferenceJudge().replay(config, events)
            comparison = compare_engine_to_reference(result, reference)
            residual = scan_residuals(result, ledger)
            runs.append(VersionRun(label, config, result, reference, comparison, residual))
        report = compare_versions(runs)
        self.assertTrue(report.consistent)
        self.assertEqual(report.semantic_mismatch_count, 0)
        self.assertGreater(report.explainable_surface_count, 0)


if __name__ == "__main__":
    unittest.main()
