import unittest

from hydrorule.indexer import build_index, serialize_index
from hydrorule.models import Rule, Sample, Trigger, Window


class IndexerTest(unittest.TestCase):
    def test_three_level_index_and_dangling_trigger(self):
        rules = [Rule("R1", "P1"), Rule("R2", "P2")]
        triggers = [
            Trigger("T1", "R1", "P1", 100, 200),
            Trigger("T2", "R2", "P2", 3700, 3800),
            Trigger("T3", "R1", "P1", 3500, 3800),
            Trigger("T4", "R1", "P1", 7300, 7400),
        ]
        windows = [Window("W0", 0, 3600), Window("W1", 3600, 7200)]
        signals = {
            "P1": [Sample(100, 1.0), Sample(150, 2.0),
                   Sample(3500, 2.5), Sample(3700, 2.7)],
            "P2": [Sample(3700, 4.0)],
        }
        result = build_index(rules, triggers, windows, signals)
        payload = serialize_index(result)

        r1_windows = payload["three_level_index"]["R1"]["windows"]
        self.assertEqual(set(r1_windows), {"W0", "W1"})
        self.assertEqual(
            r1_windows["W0"]["segments"], [[100, 200], [3500, 3600]]
        )
        self.assertEqual(
            r1_windows["W0"]["trigger_segments"],
            [[100, 200], [3500, 3800]],
        )
        self.assertEqual(
            r1_windows["W1"]["segments"], [[3600, 3800]]
        )
        self.assertEqual(r1_windows["W1"]["trigger_segments"], [])
        self.assertEqual(
            payload["three_level_index"]["R1"]["windows"]["W0"]["trigger_ids"],
            ["T1", "T3"],
        )
        aligned = {item["trigger_id"]: item
                   for item in payload["aligned_triggers"]}
        self.assertEqual(aligned["T1"]["window_id"], "W0")
        self.assertEqual(aligned["T1"]["aligned_sample_timestamps"], [100, 150])
        self.assertEqual([item["trigger_id"] for item in payload["dangling_triggers"]],
                         ["T4"])
        cross = next(item for item in payload["aligned_triggers"]
                     if item["trigger_id"] == "T3")
        self.assertEqual(cross["window_id"], "W0")
        self.assertEqual((cross["start_ts"], cross["end_ts"]), (3500, 3600))


if __name__ == "__main__":
    unittest.main()

