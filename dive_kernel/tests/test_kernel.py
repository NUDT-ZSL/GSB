import json
import os
import tempfile
import unittest

from dive.adapters import adapt_project
from dive.arbiter import Arbiter
from dive.badcases import build_bad_cases
from dive.compare import compare_engine_runs, compare_internal_models
from dive.engine import RetryEngine
from dive.errors import (
    E_RATIO_SUM,
    E_SNAPSHOT_CORRUPT,
    E_SNAPSHOT_VERSION,
    E_TIME_REGRESSION,
    E_UNKNOWN_UNIT,
    E_UNKNOWN_VERSION,
    DiveError,
)
from dive.generator import DeterministicGenerator
from dive.model import EVENT_RETRY, EVENT_TIMEOUT, Event, HOPS, SourceRef, split_budget
from dive.reference import ReferenceAdvancer, verify_against_reference
from dive.reports import build_hop_report
from dive.snapshot import STATE_VERSION, load_snapshot, write_snapshot
from dive.serializers import serialize_v1, serialize_v2, serialize_v3


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        self.specs = DeterministicGenerator(seed=42).generate()

    def test_deterministic_output(self):
        again = DeterministicGenerator(seed=42).generate()
        self.assertEqual(
            [spec.to_dict() for spec in self.specs],
            [spec.to_dict() for spec in again],
        )

    def test_required_scenarios_present(self):
        ids = {spec.call_id for spec in self.specs}
        for prefix in ("S1", "S2", "S3", "S4"):
            self.assertTrue(any(call_id.startswith(prefix) for call_id in ids))

    def test_all_times_are_second_aligned(self):
        for spec in self.specs:
            for event in spec.events:
                self.assertEqual(event.logical_time % 1000, 0)


class BudgetSplitTest(unittest.TestCase):
    def test_floor_and_remainder_to_first_hop(self):
        allocation = split_budget(5, (0.5, 0.3, 0.2))
        self.assertEqual([allocation[hop] for hop in HOPS], [3, 1, 1])

    def test_exact_allocation(self):
        allocation = split_budget(10, (0.5, 0.3, 0.2))
        self.assertEqual([allocation[hop] for hop in HOPS], [5, 3, 2])


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.specs = DeterministicGenerator(seed=7).generate()

    def test_three_versions_normalize_equivalently(self):
        projects = [
            adapt_project(serialize_v1(self.specs)),
            adapt_project(serialize_v2(self.specs)),
            adapt_project(serialize_v3(self.specs)),
        ]
        result = compare_internal_models(projects)
        self.assertTrue(result["consistent"], result)

    def test_v2_seconds_converted_to_ms(self):
        project = adapt_project(serialize_v2(self.specs))
        spec = project["calls"][0]
        self.assertEqual(spec.start_time, self.specs[0].start_time)
        self.assertEqual(spec.events[0].logical_time, self.specs[0].events[0].logical_time)

    def test_v3_explicit_seconds_converted_to_ms(self):
        payload = serialize_v3(self.specs)
        for record in payload["records"]:
            record["time-unit"] = "s"
            record["start-time"] = record["start-time"] // 1000
            record["timeout"] = record["timeout"] // 1000
            for event in record["event-seq"]:
                event["logical-time"] = event["logical-time"] // 1000
        project = adapt_project(payload)
        self.assertEqual(
            project["calls"][0].start_time, self.specs[0].start_time
        )

    def test_source_ref_contains_adapter_and_position_only(self):
        project = adapt_project(serialize_v1(self.specs))
        source = project["calls"][1].source
        self.assertEqual(source.adapter_id, "adapter-v1")
        self.assertEqual(source.record_index, 1)
        self.assertIsNone(source.event_index)


class ArbiterTest(unittest.TestCase):
    def _event(self, index, event_type, hop):
        return Event(
            call_id="c",
            logical_time=1000,
            event_type=event_type,
            hop=hop,
            retry_flag=True,
            reason="retry",
            source=SourceRef("test", 0, index),
        )

    def test_retry_beats_timeout_by_event_type_seq(self):
        arbiter = Arbiter()
        retry = self._event(0, EVENT_RETRY, 1)
        timeout = self._event(1, EVENT_TIMEOUT, 1)
        resolution = arbiter.resolve_group([retry, timeout], start_time=0)
        self.assertEqual(resolution.winner_key, 0)
        self.assertEqual(resolution.suppressed_keys, {1})
        self.assertEqual(resolution.bases[0]["decided_by"], "event_type_seq")

    def test_hop_order_breaks_equal_type_priority(self):
        arbiter = Arbiter()
        first = self._event(0, EVENT_TIMEOUT, 1)
        second = self._event(1, EVENT_TIMEOUT, 2)
        resolution = arbiter.resolve_group([second, first], start_time=0)
        self.assertEqual(resolution.winner_key, 0)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.specs = DeterministicGenerator(seed=42).generate()

    def test_reference_truth_matches_engine(self):
        engine = RetryEngine(self.specs)
        state = engine.run()
        result = verify_against_reference(self.specs, state)
        self.assertTrue(result["matched"], result)

    def test_duplicate_retries_both_consume_budget(self):
        spec = next(item for item in self.specs if item.call_id == "S4-duplicate-retries")
        engine = RetryEngine([spec])
        state = engine.run()
        self.assertEqual(state["calls"][spec.call_id]["remaining"][0], spec.allocation["acquire"] - 2)

    def test_rejected_call_stops_all_hop_budget(self):
        project = serialize_v1(self.specs)
        target = project["records"][0]
        target["events"] = [
            {"call_id": target["call_id"], "logical_time": 1000, "event_type": "arrive", "hop": "acquire", "is_retry": False},
            {"call_id": target["call_id"], "logical_time": 2000, "event_type": "fail", "hop": "acquire", "is_retry": False},
            {"call_id": target["call_id"], "logical_time": 3000, "event_type": "retry", "hop": "quality", "is_retry": True},
        ]
        adapted = adapt_project(project)
        state = RetryEngine(adapted["calls"]).run()
        call = state["calls"][target["call_id"]]
        self.assertEqual(call["terminal"], "rejected")
        self.assertEqual(call["remaining"], call["allocation"])
        self.assertEqual(call["ignored_retries"], 1)

    def test_hop_report_contains_required_metrics(self):
        state = RetryEngine(self.specs).run()
        report = build_hop_report(state)
        for hop_name in HOPS:
            hop_report = report["hops"][hop_name]
            self.assertIn("retry_rate", hop_report)
            self.assertIn("retry_arrival_delay_ms", hop_report)
            self.assertIn("terminal_distribution", hop_report)
            self.assertIn("budget_exhausted_before_terminal", hop_report)
            self.assertIn("exhausted_call_ratio", hop_report)


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.specs = DeterministicGenerator(seed=42).generate()
        self.temp_dir = tempfile.mkdtemp()
        self.snapshot_path = os.path.join(self.temp_dir, "snapshot.json")

    def test_resume_matches_full_run_and_never_double_spends(self):
        full_state = RetryEngine(self.specs).run()
        engine = RetryEngine(self.specs, snapshot_path=self.snapshot_path)
        groups = engine._group_events()
        engine.run(stop_after=max(1, len(groups) // 2))
        interrupted_commit = engine.state["commit_seq"]
        resumed = RetryEngine(self.specs, snapshot_path=self.snapshot_path)
        resumed_state = resumed.run()
        self.assertGreater(resumed_state["commit_seq"], interrupted_commit)
        comparable_full = dict(full_state)
        comparable_resumed = dict(resumed_state)
        del comparable_full["commit_seq"]
        del comparable_resumed["commit_seq"]
        self.assertEqual(comparable_full, comparable_resumed)

    def test_bad_state_version_is_rejected_and_file_preserved(self):
        RetryEngine(self.specs, snapshot_path=self.snapshot_path).run()
        with open(self.snapshot_path, encoding="utf-8") as handle:
            original = handle.read()
        state = json.loads(original)
        state["state_version"] = "wrong"
        write_snapshot(self.snapshot_path, state)
        with self.assertRaises(DiveError) as context:
            RetryEngine(self.specs, snapshot_path=self.snapshot_path)
        self.assertEqual(context.exception.code, E_SNAPSHOT_VERSION)
        self.assertTrue(os.path.exists(self.snapshot_path))

    def test_corrupt_snapshot_is_rejected(self):
        with open(self.snapshot_path, "w", encoding="utf-8") as handle:
            handle.write("{not-json")
        with self.assertRaises(DiveError) as context:
            load_snapshot(self.snapshot_path)
        self.assertEqual(context.exception.code, E_SNAPSHOT_CORRUPT)

    def test_snapshot_contains_required_state(self):
        RetryEngine(self.specs, snapshot_path=self.snapshot_path).run()
        state = load_snapshot(self.snapshot_path)
        self.assertEqual(state["state_version"], STATE_VERSION)
        for field in ("position", "calls", "terminals", "commit_seq", "processed_event_keys"):
            self.assertIn(field, state)


class CrossVersionTest(unittest.TestCase):
    def test_engine_runs_match_across_versions(self):
        specs = DeterministicGenerator(seed=99).generate()
        adapted = [
            adapt_project(serialize_v1(specs)),
            adapt_project(serialize_v2(specs)),
            adapt_project(serialize_v3(specs)),
        ]
        self.assertTrue(compare_internal_models(adapted)["consistent"])
        runs = []
        for project in adapted:
            runs.append({
                "adapter_id": project["adapter_id"],
                "state": RetryEngine(project["calls"]).run(),
            })
        self.assertTrue(compare_engine_runs(runs)["consistent"])


class RejectionTest(unittest.TestCase):
    def test_all_business_error_codes(self):
        expected = {
            "unknown_version": E_UNKNOWN_VERSION,
            "unknown_unit": E_UNKNOWN_UNIT,
            "ratio_sum": E_RATIO_SUM,
            "time_regression": E_TIME_REGRESSION,
        }
        for name, payload in build_bad_cases().items():
            with self.assertRaises(DiveError) as context:
                project = adapt_project(payload)
                RetryEngine(project["calls"]).run()
            self.assertEqual(context.exception.code, expected[name])

    def test_rejection_happens_before_snapshot_commit(self):
        temp_dir = tempfile.mkdtemp()
        snapshot_path = os.path.join(temp_dir, "snapshot.json")
        for payload in build_bad_cases().values():
            with self.assertRaises(DiveError):
                project = adapt_project(payload)
                RetryEngine(project["calls"], snapshot_path=snapshot_path).run()
        self.assertFalse(os.path.exists(snapshot_path))


if __name__ == "__main__":
    unittest.main()
