"""引擎与校验器的单元测试：关键形态 + 随机化交叉验证。"""
from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config_sync.engine import (CAT_ADD, CAT_DELETE, CAT_OVERWRITE, CAT_REWRITE,
                                INVALID_BEYOND_LATEST, INVALID_OUT_OF_RANGE,
                                INVALID_UNKNOWN_SUBSCRIBER, Engine)
from config_sync.model import Event, Inputs, Subscriber
from config_sync.verifier import Verifier


def make_inputs(events, subscribers, acks, snapshot=None, base_version=0):
    events = [Event(*e) for e in events]
    events.sort(key=lambda e: (e.version, e.ltime))
    subs = {s[0]: Subscriber(s[0], s[1], s[2]) for s in subscribers}
    ack_list = [(a[0], a[1], a[2]) for a in acks]
    return Inputs(snapshot or {}, base_version, events, subs, ack_list)


class TestDiffCategories(unittest.TestCase):
    def test_consecutive_overwrites_collapse_to_last(self):
        inputs = make_inputs(
            events=[
                (1, 1, "k1", "set", "v1", "src"),
                (2, 2, "k1", "set", "v2", "src"),
                (3, 3, "k1", "set", "v3", "src"),
            ],
            subscribers=[("s1", 0, 0)],
            acks=[],
            snapshot={"k1": "v0"},
        )
        engine = Engine(inputs)
        engine.run_batch([])
        entries = engine.diff_for("s1", base=0)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["category"], CAT_OVERWRITE)
        self.assertEqual(entries[0]["value"], "v3")
        self.assertEqual(entries[0]["version"], 3)

    def test_delete_then_rewrite(self):
        inputs = make_inputs(
            events=[
                (1, 1, "k1", "del", None, "src"),
                (2, 2, "k1", "set", "v2", "src"),
            ],
            subscribers=[("s1", 0, 0)],
            acks=[],
            snapshot={"k1": "v0"},
        )
        engine = Engine(inputs)
        engine.run_batch([])
        entries = engine.diff_for("s1", base=0)
        self.assertEqual(entries[0]["category"], CAT_REWRITE)
        self.assertEqual(entries[0]["tombstone"]["deleted_version"], 1)
        self.assertEqual(entries[0]["tombstone"]["rewritten_version"], 2)
        # 可见性以重写的逻辑时刻为准
        self.assertEqual(engine.state_at("k1", 2), "v2")
        self.assertIsNone(engine.state_at("k1", 1))

    def test_add_and_delete(self):
        inputs = make_inputs(
            events=[
                (1, 1, "k1", "set", "v1", "src"),
                (2, 2, "k2", "del", None, "src"),
            ],
            subscribers=[("s1", 0, 0)],
            acks=[],
            snapshot={"k2": "old"},
        )
        engine = Engine(inputs)
        engine.run_batch([])
        entries = {e["key"]: e for e in engine.diff_for("s1", base=0)}
        self.assertEqual(entries["k1"]["category"], CAT_ADD)
        self.assertEqual(entries["k2"]["category"], CAT_DELETE)
        # 已删除的键不得出现在生效视图中
        self.assertNotIn("k2", engine.view_at(2))

    def test_set_then_delete_is_delete(self):
        inputs = make_inputs(
            events=[
                (1, 1, "k1", "set", "v1", "src"),
                (2, 2, "k1", "del", None, "src"),
            ],
            subscribers=[("s1", 0, 0)],
            acks=[],
        )
        engine = Engine(inputs)
        engine.run_batch([])
        entries = engine.diff_for("s1", base=0)
        self.assertEqual(entries[0]["category"], CAT_DELETE)
        self.assertEqual(engine.view_at(2), {})


class TestAcks(unittest.TestCase):
    def _engine(self, acks):
        inputs = make_inputs(
            events=[(v, v, "k1", "set", f"v{v}", "src") for v in range(1, 11)],
            subscribers=[("s1", 3, 3), ("s2", 5, 5)],
            acks=acks,
        )
        engine = Engine(inputs)
        engine.run_batch(inputs.acks)
        return engine

    def test_stale_and_duplicate_do_not_advance(self):
        engine = self._engine([
            (1, "s1", 6),   # 推进 3 -> 6
            (2, "s1", 4),   # 落后，不推进
            (3, "s1", 6),   # 重复，不推进
        ])
        self.assertEqual(engine.confirmed["s1"], 6)
        self.assertEqual(engine.stale_ack_count, 2)
        self.assertEqual(engine.progress_count, 1)
        self.assertEqual(engine.invalid_acks, [])

    def test_invalid_acks(self):
        engine = self._engine([
            (1, "s1", 99),          # 越过最新发布
            (2, "ghost", 3),        # 未知订阅者
            (3, "s2", -2),          # 落在已发布范围之外
            (4, "s2", 0),           # 落在已发布范围之外
        ])
        reasons = [a["reason"] for a in engine.invalid_acks]
        self.assertEqual(reasons, [INVALID_BEYOND_LATEST,
                                   INVALID_UNKNOWN_SUBSCRIBER,
                                   INVALID_OUT_OF_RANGE,
                                   INVALID_OUT_OF_RANGE])
        self.assertEqual(engine.confirmed["s1"], 3)
        self.assertEqual(engine.confirmed["s2"], 5)
        self.assertEqual(engine.progress_count, 0)

    def test_late_arriving_stale_ack_not_marked_current(self):
        # 早发出的回执在更晚的推进之后才被处理，不得把终端记成已确认
        engine = self._engine([
            (1, "s1", 9),
            (2, "s1", 5),  # 晚处理的旧回执
        ])
        self.assertEqual(engine.confirmed["s1"], 9)
        self.assertEqual(engine.unconverged, {"s1": 1, "s2": 5})


class TestUnconverged(unittest.TestCase):
    def test_unconverged_list_and_lag(self):
        inputs = make_inputs(
            events=[(v, v, "k1", "set", f"v{v}", "src") for v in range(1, 21)],
            subscribers=[("a", 20, 20), ("b", 17, 17), ("c", 5, 5)],
            acks=[(1, "c", 12)],
        )
        engine = Engine(inputs)
        engine.run_batch(inputs.acks)
        self.assertEqual(engine.unconverged, {"b": 3, "c": 8})
        series = engine.unconverged_series
        self.assertTrue(all(x >= y for x, y in zip(series, series[1:])))
        self.assertEqual(series[-1], 2)

    def test_all_converged_empty_list(self):
        inputs = make_inputs(
            events=[(1, 1, "k1", "set", "v1", "src")],
            subscribers=[("a", 1, 1), ("b", 0, 0)],
            acks=[(1, "b", 1)],
        )
        engine = Engine(inputs)
        engine.run_batch(inputs.acks)
        self.assertEqual(engine.unconverged, {})


class TestReview(unittest.TestCase):
    def test_review_consistent_with_overall(self):
        inputs = make_inputs(
            events=[
                (1, 1, "k1", "set", "v1", "src"),
                (2, 2, "k1", "del", None, "src"),
                (3, 3, "k1", "set", "v3", "src"),
                (4, 4, "k2", "set", "x", "src"),
            ],
            subscribers=[("s1", 1, 1)],
            acks=[(1, "s1", 99)],
            snapshot={"k2": "y"},
        )
        engine = Engine(inputs)
        engine.run_batch(inputs.acks)
        info = engine.review("s1")
        self.assertEqual(info["confirmed_version"], 1)
        self.assertEqual(info["lag_versions"], 3)
        cats = {e["key"]: e["category"] for e in info["diff_entries"]}
        self.assertEqual(cats, {"k1": CAT_REWRITE, "k2": CAT_OVERWRITE})
        self.assertEqual(len(info["invalid_acks"]), 1)
        self.assertEqual(len(info["tombstone_conflicts"]), 1)


class TestRandomizedCrossCheck(unittest.TestCase):
    def test_engine_matches_verifier(self):
        for seed in range(5):
            rng = random.Random(seed)
            num_keys, num_versions = 60, 120
            keys = [f"k{i}" for i in range(num_keys)]
            events = []
            ltime = 0
            for v in range(1, num_versions + 1):
                for _ in range(rng.randint(0, 6)):
                    ltime += 1
                    k = rng.choice(keys)
                    if rng.random() < 0.1:
                        events.append((v, ltime, k, "del", None, "src"))
                    else:
                        events.append((v, ltime, k, "set", f"v{ltime}", "src"))
            snapshot = {k: f"s{k}" for k in rng.sample(keys, 30)}
            subs = []
            for i in range(25):
                confirmed = rng.randint(0, num_versions)
                position = rng.randint(confirmed, num_versions)
                subs.append((f"s{i}", confirmed, position))
            acks = []
            for i in range(200):
                kind = rng.random()
                if kind < 0.5:
                    acks.append((i, f"s{rng.randrange(25)}",
                                 rng.randint(0, num_versions)))
                elif kind < 0.7:
                    acks.append((i, f"s{rng.randrange(25)}",
                                 num_versions + rng.randint(1, 9)))
                elif kind < 0.85:
                    acks.append((i, f"ghost{rng.randrange(5)}",
                                 rng.randint(0, num_versions)))
                else:
                    acks.append((i, f"s{rng.randrange(25)}",
                                 -rng.randint(0, 3)))
            inputs = make_inputs(events, subs, acks, snapshot=snapshot)
            engine = Engine(inputs)
            engine.run_batch(inputs.acks)
            report = Verifier(inputs).compare(engine)
            self.assertEqual(report["total_mismatch"], 0,
                             f"seed={seed}: {report}")


if __name__ == "__main__":
    unittest.main()
