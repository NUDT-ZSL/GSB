from __future__ import annotations

import json
import unittest

from solar_aggregator.canonical import atomic_write_json
from solar_aggregator.checkpoint import CheckpointError, CheckpointStore
from solar_aggregator.runner import execute_scenario

from tests.support import SCENARIO_ROOT, ensure_scenarios, fresh_test_dir, walk_bytes


def setUpModule() -> None:
    ensure_scenarios()


class CheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = fresh_test_dir("checkpoint")
        cls.scenario = SCENARIO_ROOT / "consumer_decline"
        cls.full_dir = cls.root / "full"
        cls.resumed_dir = cls.root / "resumed"
        cls.full = execute_scenario(cls.scenario, output_dir=cls.full_dir)
        cls.checkpoint = cls.root / "state.json"
        cls.interrupted = execute_scenario(
            cls.scenario,
            checkpoint_path=cls.checkpoint,
            checkpoint_every=1,
            stop_at_tick=59,
        )
        assert cls.interrupted.result is None
        cls.resumed = execute_scenario(
            cls.scenario,
            output_dir=cls.resumed_dir,
            checkpoint_path=cls.checkpoint,
            checkpoint_every=10,
            resume=True,
        )

    def test_resume_matches_uninterrupted_replay_byte_for_byte(self) -> None:
        self.assertIsNotNone(self.full.result)
        self.assertIsNotNone(self.resumed.result)
        self.assertEqual(
            walk_bytes(self.full_dir),
            walk_bytes(self.resumed_dir),
        )
        self.assertTrue(self.resumed.oracle_report["ok"])

    def test_checkpoint_has_required_progress_fields_and_monotonic_generation(self) -> None:
        state = CheckpointStore(self.checkpoint).load()
        self.assertGreaterEqual(state["generation"], 2)
        self.assertEqual(state["last_completed_tick"], self.resumed.result.next_tick - 1)
        for topic_state in state["topics"].values():
            self.assertIn("arrival_cursor", topic_state)
            self.assertIn("consumed_total", topic_state)
            self.assertIn("concurrency", topic_state)
            self.assertIn("batch", topic_state)
            self.assertIn("dropped_total", topic_state)
            self.assertIn("dropped_by_level", topic_state)
        info = CheckpointStore(self.checkpoint).inspect()
        self.assertEqual(info["checkpoint_version"], 2)
        self.assertGreater(info["generation"], self.interrupted.checkpoint_generation)

    def test_version_change_is_detected_and_not_overwritten(self) -> None:
        path = self.root / "old-version.json"
        atomic_write_json(
            path,
            {
                "checkpoint_version": 1,
                "generation": 99,
                "scenario_fingerprint": "old",
            },
        )
        store = CheckpointStore(path)
        with self.assertRaises(CheckpointError) as load_context:
            store.load()
        self.assertEqual(load_context.exception.code, "E_CHECKPOINT_VERSION")
        with self.assertRaises(CheckpointError) as save_context:
            store.save(
                {"scenario": "consumer_decline"},
                expected_generation=0,
                scenario_fingerprint="new",
            )
        self.assertEqual(save_context.exception.code, "E_CHECKPOINT_VERSION")
        old = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(old["checkpoint_version"], 1)
        self.assertEqual(old["generation"], 99)

    def test_stale_writer_cannot_overwrite_newer_generation(self) -> None:
        path = self.root / "stale.json"
        store = CheckpointStore(path)
        state = {"scenario": "consumer_decline", "next_tick": 1}
        generation = store.save(
            state, expected_generation=0, scenario_fingerprint="fingerprint"
        )
        self.assertEqual(generation, 1)
        with self.assertRaises(CheckpointError) as stale_context:
            store.save(
                {"scenario": "consumer_decline", "next_tick": 2},
                expected_generation=0,
                scenario_fingerprint="fingerprint",
            )
        self.assertEqual(stale_context.exception.code, "E_CHECKPOINT_STALE")
        latest = store.load(expected_scenario_fingerprint="fingerprint")
        self.assertEqual(latest["next_tick"], 1)
        self.assertEqual(latest["generation"], 1)
        self.assertFalse(
            any(path.parent.glob(f".{path.name}.*")),
            "atomic temporary files must not remain",
        )


if __name__ == "__main__":
    unittest.main()

