import unittest

from prefetch_orchestrator.generator import generate_scenario
from prefetch_orchestrator.ledger import finalize_ledger, run_scenario
from prefetch_orchestrator.query import query_batch, query_step


class QueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scenario = generate_scenario()
        cls.ledger = finalize_ledger(run_scenario(scenario))

    def test_query_step_returns_reasons_and_timeline(self):
        result = query_step(self.ledger, 7, depth=3)
        self.assertEqual(result["batch_id"], "B007")
        self.assertEqual(result["recommended_depth"], "3")
        record = result["depth_records"]["3"]
        self.assertEqual(record["comm"]["duration"], 13)
        self.assertTrue(result["why_not_inserted_or_idle"])

    def test_query_batch_locates_owner_step_and_capacity_peak(self):
        result = query_batch(self.ledger, "b009", depth=3)
        self.assertEqual(result["batch_id"], "B009")
        self.assertEqual(result["step"], 9)
        record = result["depth_records"]["3"]
        self.assertIsNotNone(record["load_job"])
        self.assertEqual(record["load_job"]["origin_step"], 6)
        self.assertTrue(record["buffered_full_at"])
        self.assertTrue(record["buffered_full_at"][0]["reached_buffer_cap"])

    def test_query_unknown_ids_raise(self):
        with self.assertRaises(KeyError):
            query_step(self.ledger, 99)
        with self.assertRaises(KeyError):
            query_batch(self.ledger, "B999")


if __name__ == "__main__":
    unittest.main()
