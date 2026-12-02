import json
from pathlib import Path
import tempfile
import unittest

from rescue_kernel import (
    E_DEL_CONFLICT,
    E_DEP_CYCLE,
    E_DEP_UNKNOWN,
    E_DUP_ID,
    KernelEngine,
    STATE_BLOCKED,
    STATE_NORMAL,
    STATE_REMOVED,
)


class KernelTest(unittest.TestCase):
    def make_case(self, resources, events):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        resource_dir = root / "resources"
        resource_dir.mkdir()
        (resource_dir / "objects.json").write_text(
            json.dumps(resources), encoding="utf-8")
        events_path = root / "events.json"
        events_path.write_text(
            json.dumps({"events": events}), encoding="utf-8")
        return resource_dir, events_path, root / "state"

    def engine(self, resources, events, **kwargs):
        resource_dir, events_path, state_dir = self.make_case(
            resources, events)
        return KernelEngine(
            resource_dir, events_path, state_dir, **kwargs)

    def test_reverse_dependency_removal_and_callback_once(self):
        resources = [
            {"id": "s", "type": "session", "finalizers": ["s-release"]},
            {"id": "t", "type": "task", "finalizers": ["t-flush"],
             "depends_on": ["s"]},
            {"id": "m", "type": "message", "finalizers": ["m-deliver"],
             "depends_on": ["t"]},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": "s",
             "request_id": "d-s"},
            {"time": 1, "action": "delete", "object_id": "t",
             "request_id": "d-t"},
            {"time": 1, "action": "delete", "object_id": "m",
             "request_id": "d-m"},
        ]
        engine = self.engine(resources, events)
        result = engine.run()
        report = result["report"]

        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(engine.removal_order, ["m", "t", "s"])
        self.assertTrue(
            report["removal_order_reverse_dependency_valid"])
        self.assertEqual(
            engine.progress["callback_counts"],
            {
                "s": {"s-release": 1},
                "t": {"t-flush": 1},
                "m": {"m-deliver": 1},
            },
        )
        for log in engine.logs:
            self.assertIsNotNone(log["request_id"])
            self.assertIn("remaining_finalizers", log)
            self.assertIn("blocking_reason", log)
        self.assertEqual(
            json.loads((engine.state_dir / "objects.json").read_text()),
            [],
        )
        self.assertEqual(
            len(json.loads(
                (engine.state_dir / "tombstones.json").read_text())),
            3,
        )

    def test_blocked_object_keeps_dependency_chain(self):
        resources = [
            {"id": "s", "type": "session", "finalizers": ["s-release"]},
            {"id": "t", "type": "task", "finalizers": ["t-flush"],
             "depends_on": ["s"]},
            {"id": "m", "type": "message", "finalizers": ["m-deliver"],
             "depends_on": ["t"]},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": "s",
             "request_id": "d-s"},
        ]
        engine = self.engine(resources, events)
        result = engine.run()

        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(engine.resources["s"].state, STATE_BLOCKED)
        self.assertEqual(engine.resources["t"].state, STATE_NORMAL)
        self.assertEqual(engine.resources["m"].state, STATE_NORMAL)
        self.assertEqual(engine.removal_order, [])
        self.assertIn(
            ["s", "t", "m"],
            engine.resources["s"].dependency_chains,
        )
        blocked = result["report"]["blocked"]
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0]["object_id"], "s")
        self.assertEqual(
            blocked[0]["remaining_finalizers"], ["s-release"])

    def test_revoke_reference_unblocks_and_removes(self):
        resources = [
            {"id": "s", "type": "session", "finalizers": []},
            {"id": "t", "type": "task", "finalizers": [],
             "depends_on": ["s"]},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": "s",
             "request_id": "d-s"},
            {"time": 2, "action": "revoke_reference", "object_id": "t",
             "reference": "s", "request_id": "u-t"},
        ]
        engine = self.engine(resources, events)
        result = engine.run()

        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(engine.removal_order, ["s"])
        self.assertEqual(engine.resources["t"].state, STATE_NORMAL)
        self.assertEqual(engine.resources["t"].dependencies, [])

    def test_manifest_errors_are_stable_and_use_business_codes(self):
        resource_dir, events_path, state_dir = self.make_case([], [])
        (resource_dir / "b.json").write_text(json.dumps([
            {"id": "a", "type": "message", "depends_on": ["missing"]},
            {"id": "a", "type": "task"},
        ]), encoding="utf-8")
        (resource_dir / "a.json").write_text(json.dumps([
            {"id": "c", "type": "session", "depends_on": ["d"]},
            {"id": "d", "type": "session", "depends_on": ["c"]},
        ]), encoding="utf-8")
        engine = KernelEngine(resource_dir, events_path, state_dir)
        result = engine.run()

        self.assertEqual(result["status"], "INVALID")
        errors = result["report"]["errors"]
        self.assertEqual(
            [(item["file"], item["code"], item["object_id"])
             for item in errors],
            [
                ("a.json", E_DEP_CYCLE, "c"),
                ("a.json", E_DEP_CYCLE, "d"),
                ("b.json", E_DEP_UNKNOWN, "a"),
                ("b.json", E_DUP_ID, "a"),
            ],
        )

    def test_same_time_reverse_dependency_conflicts_with_delete(self):
        resources = [
            {"id": "s", "type": "session", "finalizers": ["s-release"]},
            {"id": "n", "type": "message", "finalizers": []},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": "s",
             "request_id": "d-s"},
            {"time": 1, "action": "add_dependency", "object_id": "n",
             "reference": "s", "request_id": "add-n"},
        ]
        engine = self.engine(resources, events)
        result = engine.run()

        self.assertEqual(result["status"], "COMPLETE")
        self.assertIsNone(engine.resources["s"].deleted_at)
        self.assertEqual(engine.resources["s"].state, STATE_NORMAL)
        self.assertEqual(engine.resources["n"].dependencies, ["s"])
        conflicts = result["report"]["conflicts"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["code"], E_DEL_CONFLICT)
        self.assertEqual(conflicts[0]["object_ids"], ["s", "n"])

    def test_update_same_time_causes_occ_retry_but_one_callback(self):
        resources = [
            {"id": "m", "type": "message", "finalizers": ["deliver"]},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": "m",
             "request_id": "del", "expected_version": 0},
            {"time": 1, "action": "update", "object_id": "m",
             "request_id": "upd"},
        ]
        engine = self.engine(resources, events)
        result = engine.run()

        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(
            engine.progress["callback_counts"],
            {"m": {"deliver": 1}},
        )
        self.assertEqual(engine.progress["version_conflicts"], {"m": 1})
        self.assertEqual(
            [log["result"] for log in engine.logs],
            ["ACCEPTED", "VERSION_CONFLICT", "SUCCESS", "REMOVED"],
        )
        self.assertEqual(engine.logs[1]["backoff_seq"], 1)

    def test_failure_resume_matches_uninterrupted_trace(self):
        resources = [
            {"id": "s", "type": "session",
             "finalizers": ["s1", "s2"], "expected_cleanup_seq": 0},
            {"id": "t", "type": "task", "finalizers": ["t1"],
             "depends_on": ["s"], "expected_cleanup_seq": 1},
            {"id": "m", "type": "message", "finalizers": ["m1"],
             "depends_on": ["t"], "expected_cleanup_seq": 2},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": object_id,
             "request_id": "r-" + object_id}
            for object_id in ("s", "t", "m")
        ]
        uninterrupted = self.engine(resources, events)
        uninterrupted_result = uninterrupted.run()
        self.assertEqual(uninterrupted_result["status"], "COMPLETE")

        resource_dir, events_path, state_dir = self.make_case(
            resources, events)
        interrupted_calls = []

        def count_first(resource, finalizer):
            interrupted_calls.append((resource.object_id, finalizer))

        interrupted = KernelEngine(
            resource_dir, events_path, state_dir,
            reset=True, fail_after_callbacks=2, callback=count_first)
        first = interrupted.run()
        self.assertEqual(first["status"], "INTERRUPTED")
        self.assertTrue((state_dir / "failure.json").exists())
        self.assertEqual(len(interrupted_calls), 2)

        resumed_calls = []

        def count_resumed(resource, finalizer):
            resumed_calls.append((resource.object_id, finalizer))

        resumed = KernelEngine(
            resource_dir, events_path, state_dir, callback=count_resumed)
        second = resumed.run()
        self.assertEqual(second["status"], "COMPLETE")
        self.assertEqual(len(resumed_calls), 2)
        self.assertEqual(len(interrupted_calls) + len(resumed_calls), 4)
        self.assertEqual(
            resumed.progress["completion_trace"],
            uninterrupted.progress["completion_trace"],
        )
        self.assertEqual(resumed.logs, uninterrupted.logs)
        self.assertEqual(resumed.removal_order, uninterrupted.removal_order)
        self.assertEqual(
            resumed.progress["callback_counts"],
            uninterrupted.progress["callback_counts"],
        )

    def test_incremental_and_full_reference_are_equal(self):
        resources = []
        events = []
        for index in range(20):
            session_id = "s%d" % index
            task_id = "t%d" % index
            message_id = "m%d" % index
            resources.extend([
                {"id": session_id, "type": "session",
                 "finalizers": ["s-fin"], "expected_cleanup_seq": 0},
                {"id": task_id, "type": "task",
                 "finalizers": ["t-fin"], "depends_on": [session_id],
                 "expected_cleanup_seq": 1},
                {"id": message_id, "type": "message",
                 "finalizers": ["m-fin"], "depends_on": [task_id],
                 "expected_cleanup_seq": 2},
            ])
            events.extend([
                {"time": 1, "action": "delete", "object_id": message_id,
                 "request_id": "d-" + message_id},
                {"time": 1, "action": "delete", "object_id": task_id,
                 "request_id": "d-" + task_id},
                {"time": 1, "action": "delete", "object_id": session_id,
                 "request_id": "d-" + session_id},
            ])
        engine = self.engine(resources, events)
        result = engine.run()
        self.assertEqual(result["status"], "COMPLETE")
        comparison = engine.compare_with_full_reference()

        self.assertTrue(comparison["all_equal"])
        self.assertTrue(comparison["callback_total_equal"])
        self.assertTrue(comparison["per_object_callback_counts_equal"])
        self.assertEqual(comparison["incremental"]["callback_total"], 60)
        self.assertEqual(
            result["report"]["advance_metrics"]["full_graph_scans"], 0)

    def test_wal_replay_after_process_stop_between_checkpoints(self):
        resources = [
            {"id": "s", "type": "session", "finalizers": ["s1"]},
            {"id": "t", "type": "task", "finalizers": ["t1"],
             "depends_on": ["s"]},
            {"id": "m", "type": "message", "finalizers": ["m1"],
             "depends_on": ["t"]},
        ]
        events = [
            {"time": 1, "action": "delete", "object_id": object_id,
             "request_id": "r-" + object_id}
            for object_id in ("s", "t", "m")
        ]
        uninterrupted = self.engine(resources, events)
        uninterrupted.run()

        resource_dir, events_path, state_dir = self.make_case(
            resources, events)
        stopped = KernelEngine(resource_dir, events_path, state_dir)
        self.assertTrue(stopped._prepare())
        self.assertTrue(stopped._load_events())
        stopped._save_state = lambda derive=True: None
        stopped._process_bucket(stopped.events)
        self.assertTrue((state_dir / "wal.jsonl").exists())
        self.assertGreater(
            (state_dir / "wal.jsonl").stat().st_size, 0)
        self.assertEqual(
            json.loads((state_dir / "objects.json").read_text())[0]["state"],
            "NORMAL",
        )

        resumed = KernelEngine(resource_dir, events_path, state_dir)
        result = resumed.run()
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(resumed.logs, uninterrupted.logs)
        self.assertEqual(resumed.removal_order, uninterrupted.removal_order)
        self.assertEqual(
            resumed.progress["callback_counts"],
            uninterrupted.progress["callback_counts"],
        )
        self.assertFalse((state_dir / "wal.jsonl").exists())


if __name__ == "__main__":
    unittest.main()

