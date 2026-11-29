"""验收测试：单位归一、确定性、增量/全量一致、参考调度器核对、账目不变量。"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gsb import generator, loader, recompute, reference
from gsb.model import parse_cpu_millicores, parse_memory_mib, parse_priority
from gsb.scheduler import SimState, simulate


class TestUnits(unittest.TestCase):
    def test_cpu(self):
        self.assertEqual(parse_cpu_millicores(2), 2000)
        self.assertEqual(parse_cpu_millicores(2.5), 2500)
        self.assertEqual(parse_cpu_millicores("2500m"), 2500)
        self.assertEqual(parse_cpu_millicores("4.0"), 4000)

    def test_memory(self):
        self.assertEqual(parse_memory_mib(6144), 6144)
        self.assertEqual(parse_memory_mib("6144Mi"), 6144)
        self.assertEqual(parse_memory_mib("6Gi"), 6144)
        self.assertEqual(parse_memory_mib("1Ti"), 1048576)

    def test_priority(self):
        self.assertEqual(parse_priority(4), 4)
        self.assertEqual(parse_priority("critical"), 5)
        self.assertEqual(parse_priority("minimal"), 1)


class AcceptanceBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="gsb-test-")
        cls.sample_dir = os.path.join(cls.tmp, "samples")
        generator.generate(cls.sample_dir, seed=generator.DEFAULT_SEED)
        cls.sample = loader.load_sample(cls.sample_dir)
        cls.state, cls.tick_logs, cls.snapshots, _ = recompute.run_baseline(
            cls.sample.jobs, cls.sample.nodes, cls.sample.volumes, cls.sample.events
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)


class TestAcceptance(AcceptanceBase):
    def test_incremental_matches_full(self):
        result = recompute.recompute_with_change(
            self.sample.jobs, self.sample.nodes, self.sample.volumes,
            self.sample.events, self.sample.change, self.snapshots,
        )
        self.assertTrue(result["consistent"], result.get("first_mismatch"))

    def test_reference_scheduler_matches(self):
        ref = reference.reference_schedule(
            self.sample.jobs, self.sample.nodes, self.sample.volumes,
            self.sample.events,
        )
        mismatches = reference.cross_check(self.sample.jobs, self.tick_logs, ref)
        self.assertEqual(mismatches, [])

    def test_occupancy_never_exceeds_capacity(self):
        node_defs = {n.name: n for n in self.sample.nodes}
        vol_defs = {v.name: v for v in self.sample.volumes}
        for tick, log in self.tick_logs.items():
            for name, used in log["occupancy"].items():
                node = node_defs[name]
                self.assertLessEqual(used["cores_mc"], node.cores_mc, (tick, name))
                self.assertLessEqual(used["mem_mib"], node.mem_mib, (tick, name))
            for name, used in log["volume_usage"].items():
                self.assertLessEqual(used, vol_defs[name].max_attachments, (tick, name))

    def test_queue_positions_stable_and_ordered(self):
        for tick, log in self.tick_logs.items():
            keys = [tuple(entry["queue_key"]) for entry in log["queue"]]
            self.assertEqual(keys, sorted(keys), tick)
            positions = [entry["position"] for entry in log["queue"]]
            self.assertEqual(positions, list(range(1, len(positions) + 1)), tick)

    def test_reallocation_records_closed(self):
        for record in self.state.reallocations:
            self.assertIn(record["conclusion"], ("reallocated", "no_node_available"))
            if record["conclusion"] == "reallocated":
                self.assertIsNotNone(record["to_node"])

    def test_provenance_points_to_source_lines(self):
        for job in self.sample.jobs:
            src = job.provenance["shard_id"]
            path = os.path.join(self.sample_dir, src.path)
            self.assertTrue(os.path.exists(path))
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            self.assertGreaterEqual(src.line, 1)
            self.assertLessEqual(src.line, len(lines))
            self.assertIn(job.shard_id, lines[src.line - 1])

    def test_deterministic_rerun(self):
        other = os.path.join(self.tmp, "samples-2")
        generator.generate(other, seed=generator.DEFAULT_SEED)
        for name in os.listdir(self.sample_dir):
            with open(os.path.join(self.sample_dir, name), "rb") as fh:
                first = fh.read()
            with open(os.path.join(other, name), "rb") as fh:
                second = fh.read()
            self.assertEqual(first, second, name)
        sample2 = loader.load_sample(other)
        state2 = SimState(sample2.jobs, sample2.nodes, sample2.volumes)
        cap = loader.compute_tick_cap(sample2.jobs, sample2.events)
        logs2 = simulate(state2, sample2.events_by_tick, 0, cap)
        self.assertEqual(
            json.dumps(self.tick_logs, sort_keys=True),
            json.dumps(logs2, sort_keys=True),
        )


if __name__ == "__main__":
    unittest.main()
