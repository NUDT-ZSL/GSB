import os
import shutil
import tempfile
import unittest

from migrator import datagen, model, planner
from migrator.cli import main
from migrator.ledger import (LEDGER_NAME, canonical_json, load_ledger,
                             query, run_pipeline, verify_acceptance,
                             write_ledger)


def base_config(watermark=1_000_000, window=1000, bandwidth=1_000_000):
    return {
        "maintenance_node": "node-c",
        "nodes": [{"node_id": f"node-{ch}"} for ch in "abcd"],
        "batch_byte_watermark": watermark,
        "window_seconds": window,
        "migration_bandwidth_bps": bandwidth,
    }


class ViewTests(unittest.TestCase):
    def test_reject_declared_mismatch_and_duplicate_membership(self):
        manifest = [
            {"shard_id": "S1", "size_bytes": 100, "declared_replicas": 3},
            {"shard_id": "S2", "size_bytes": 200, "declared_replicas": 2},
        ]
        placements = [
            {"shard_id": "S1", "size_bytes": 100, "nodes": ["node-a", "node-b"]},
            {"shard_id": "S2", "size_bytes": 200,
             "nodes": ["node-a", "node-a", "node-c"]},
        ]
        view = model.build_view(manifest, placements, [], base_config())
        codes = {entry["code"] for entry in view["rejections"]}
        self.assertIn(model.REJ_DECLARED_COUNT_MISMATCH, codes)
        self.assertIn(model.REJ_DUPLICATE_NODE_MEMBERSHIP, codes)
        self.assertEqual(view["valid_shard_ids"], [])

    def test_fragile_shard_detected(self):
        manifest = [{"shard_id": "S1", "size_bytes": 100, "declared_replicas": 1}]
        placements = [{"shard_id": "S1", "size_bytes": 100, "nodes": ["node-c"]}]
        heat = [{"shard_id": "S1", "requests_per_window": 500}]
        view = model.build_view(manifest, placements, heat, base_config())
        self.assertEqual(view["fragile_shard_ids"], ["S1"])
        items = model.build_migration_items(view)
        self.assertEqual(items[0]["tier"], model.TIER_FRAGILE_SINGLE_COPY)


class PriorityTests(unittest.TestCase):
    def _item(self, sid, replicas, requests_value, hot_threshold=500):
        return {
            "shard_id": sid,
            "node_id": "node-c",
            "recording_id": "R",
            "size_bytes": 100,
            "requests_per_window": requests_value,
            "actual_replicas": replicas,
            "is_fragile": replicas == 1,
        }

    def test_hot_low_redundancy_after_cold_and_resilient(self):
        config = base_config()
        # 8 个分片：top 25% -> 2 个热点，保证热点冗余不足与热点冗余充足同时出现
        manifest = [
            {"shard_id": "cold-good", "size_bytes": 100, "declared_replicas": 3},
            {"shard_id": "cold-low", "size_bytes": 100, "declared_replicas": 2},
            {"shard_id": "hot-good", "size_bytes": 100, "declared_replicas": 3},
            {"shard_id": "hot-low", "size_bytes": 100, "declared_replicas": 2},
            {"shard_id": "fragile", "size_bytes": 100, "declared_replicas": 1},
            {"shard_id": "filler-1", "size_bytes": 100, "declared_replicas": 3},
            {"shard_id": "filler-2", "size_bytes": 100, "declared_replicas": 3},
            {"shard_id": "filler-3", "size_bytes": 100, "declared_replicas": 3},
        ]
        placements = [
            {"shard_id": "cold-good", "nodes": ["node-a", "node-b", "node-c"]},
            {"shard_id": "cold-low", "nodes": ["node-a", "node-c"]},
            {"shard_id": "hot-good", "nodes": ["node-a", "node-b", "node-c"]},
            {"shard_id": "hot-low", "nodes": ["node-b", "node-c"]},
            {"shard_id": "fragile", "nodes": ["node-c"]},
            {"shard_id": "filler-1", "nodes": ["node-a", "node-b", "node-c"]},
            {"shard_id": "filler-2", "nodes": ["node-a", "node-b", "node-d"]},
            {"shard_id": "filler-3", "nodes": ["node-a", "node-b", "node-d"]},
        ]
        heat = [
            {"shard_id": "cold-good", "requests_per_window": 10},
            {"shard_id": "cold-low", "requests_per_window": 20},
            {"shard_id": "hot-good", "requests_per_window": 900},
            {"shard_id": "hot-low", "requests_per_window": 800},
            {"shard_id": "fragile", "requests_per_window": 30},
            {"shard_id": "filler-1", "requests_per_window": 40},
            {"shard_id": "filler-2", "requests_per_window": 50},
            {"shard_id": "filler-3", "requests_per_window": 60},
        ]
        view = model.build_view(manifest, placements, heat, config)
        items = model.build_migration_items(view)
        order = [item["shard_id"] for item in items]
        self.assertLess(order.index("hot-low"), order.index("fragile"))
        self.assertGreater(order.index("hot-low"), order.index("cold-low"))
        self.assertGreater(order.index("hot-low"), order.index("cold-good"))
        self.assertEqual(order.index("fragile"), len(order) - 1)
        tier_by_shard = {item["shard_id"]: item["tier"] for item in items}
        self.assertEqual(tier_by_shard["cold-good"], model.TIER_COLD_RESILIENT)
        self.assertEqual(tier_by_shard["cold-low"], model.TIER_COLD_LOW_REDUNDANCY)
        self.assertEqual(tier_by_shard["hot-good"], model.TIER_HOT_RESILIENT)
        self.assertEqual(tier_by_shard["hot-low"], model.TIER_HOT_LOW_REDUNDANCY)
        self.assertEqual(tier_by_shard["fragile"], model.TIER_FRAGILE_SINGLE_COPY)


class BatchAndRiskTests(unittest.TestCase):
    def _pipeline(self, **config_kwargs):
        config = base_config(**config_kwargs)
        manifest = [
            {"shard_id": "A", "size_bytes": 400_000, "declared_replicas": 2},
            {"shard_id": "B", "size_bytes": 700_000, "declared_replicas": 2},
            {"shard_id": "C", "size_bytes": 300_000, "declared_replicas": 1},
            {"shard_id": "D", "size_bytes": 5_000_000, "declared_replicas": 2},
        ]
        placements = [
            {"shard_id": "A", "nodes": ["node-a", "node-c"]},
            {"shard_id": "B", "nodes": ["node-b", "node-c"]},
            {"shard_id": "C", "nodes": ["node-c"]},
            {"shard_id": "D", "nodes": ["node-a", "node-c"]},
        ]
        heat = [
            {"shard_id": "A", "requests_per_window": 100},
            {"shard_id": "B", "requests_per_window": 200},
            {"shard_id": "C", "requests_per_window": 300},
            {"shard_id": "D", "requests_per_window": 400},
        ]
        return run_pipeline(manifest, placements, heat, config)

    def test_watermark_window_and_residue_isolation(self):
        ledger, _ = self._pipeline(watermark=1_000_000, window=1, bandwidth=1_000_000)
        for batch in ledger["batches"]:
            self.assertLessEqual(batch["bytes"], 1_000_000)
            self.assertIn("窗口剩余", batch["window_comparison"])
        executed = {sid for batch in ledger["batches"]
                    if batch["decision"] == "executed"
                    for sid in batch["shard_ids"]}
        residue = {entry["shard_id"] for entry in ledger["residues"]}
        self.assertTrue(executed.isdisjoint(residue))
        self.assertEqual(
            executed | residue,
            {item["shard_id"] for item in ledger["eviction_order"]})
        reason_codes = {entry["reason_code"] for entry in ledger["residues"]}
        self.assertIn(planner.RESIDUE_EXCEEDS_WATERMARK, reason_codes)
        self.assertIn(planner.RESIDUE_WINDOW_EXHAUSTED, reason_codes)

    def test_risk_batch_blocked_and_final_view_clean(self):
        ledger, _ = self._pipeline(watermark=2_000_000, window=1000, bandwidth=1_000_000)
        risk_batches = [b for b in ledger["batches"] if b["risk"]["is_risk_batch"]]
        self.assertTrue(risk_batches)
        for batch in risk_batches:
            self.assertEqual(batch["decision"], "blocked")
            self.assertTrue(
                all(risk["available_after"] == 0
                    for risk in batch["risk"]["risk_shards"]))
        blocked_ids = {sid for batch in risk_batches for sid in batch["shard_ids"]}
        residue_ids = {entry["shard_id"] for entry in ledger["residues"]}
        self.assertTrue(blocked_ids.issubset(residue_ids))
        self.assertTrue(ledger["final_view_check"]["passed"])
        acceptance = verify_acceptance(ledger)
        self.assertTrue(acceptance["passed"], acceptance)

    def test_migrated_replica_removed_from_maintenance_view(self):
        ledger, _ = self._pipeline(watermark=2_000_000, window=1000, bandwidth=1_000_000)
        for batch in ledger["batches"]:
            if batch["decision"] != "executed":
                continue
            for sid in batch["shard_ids"]:
                self.assertNotIn("node-c", ledger["final_membership"][sid])


class DeterminismTests(unittest.TestCase):
    def test_same_params_byte_identical(self):
        tmp = tempfile.mkdtemp()
        try:
            first = os.path.join(tmp, "a")
            second = os.path.join(tmp, "b")
            params = dict(datagen.DEFAULT_PARAMS)
            params["inject_inconsistency"] = True
            for target in (first, second):
                dataset = datagen.generate_dataset(params)
                datagen.write_dataset(dataset, target)
            for name in ("shards.json", "placements.json", "heat.json", "config.json"):
                with open(os.path.join(first, name), "rb") as left, \
                        open(os.path.join(second, name), "rb") as right:
                    self.assertEqual(left.read(), right.read())
        finally:
            shutil.rmtree(tmp)


class CliTests(unittest.TestCase):
    def test_end_to_end_cli_and_query(self):
        tmp = tempfile.mkdtemp()
        data_dir = os.path.join(tmp, "data")
        try:
            self.assertEqual(
                main(["generate", "--data-dir", data_dir,
                      "--inject-inconsistency", "--window-seconds", "900"]), None)
            self.assertEqual(main(["run", "--data-dir", data_dir]), None)
            self.assertTrue(os.path.exists(os.path.join(data_dir, LEDGER_NAME)))
            result = load_ledger(data_dir)
            self.assertTrue(verify_acceptance(result)["passed"])
            self.assertTrue(result["rejections"])
            target_sid = result["eviction_order"][0]["shard_id"]
            answer = query(result, shard_id=target_sid)
            self.assertIn("rationale", answer["shard"])
            batch_id = answer["shard"]["batch_id"]
            if batch_id:
                batch_answer = query(result, batch_id=batch_id)
                self.assertIn("risk_shards", batch_answer["batch"])
            self.assertEqual(main(["verify", "--data-dir", data_dir]), 0)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
