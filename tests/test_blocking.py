import json
import unittest

from h2_window.core import replay_events
from h2_window.diagnostics import diagnose
from h2_window.events import load_events_from_text


def _events(*rows):
    return load_events_from_text(
        "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n"
    )


class HeadOfLineBlockingTests(unittest.TestCase):
    def setUp(self):
        self.events = _events(
            {
                "seq": 1,
                "time": 0,
                "type": "SETTINGS",
                "initial_window_size": 65535,
                "max_frame_size": 16384,
            },
            {
                "seq": 2,
                "time": 1,
                "type": "HEADERS",
                "stream_id": 1,
                "priority": {"weight": 256},
            },
            {
                "seq": 3,
                "time": 1,
                "type": "HEADERS",
                "stream_id": 3,
                "priority": {"weight": 1},
            },
            {"seq": 4, "time": 2, "type": "DATA", "stream_id": 1, "length": 70000},
            {"seq": 5, "time": 3, "type": "DATA", "stream_id": 3, "length": 5000},
            {
                "seq": 6,
                "time": 4,
                "type": "WINDOW_UPDATE",
                "stream_id": 0,
                "increment": 5000,
            },
        )
        self.result = replay_events(self.events)

    def test_connection_window_starvation_is_attributed(self):
        blocking = self.result.blocking_report
        episode = next(
            item
            for item in blocking["episodes"]
            if item["stream_id"] == 3
        )
        self.assertEqual(episode["start_time"], 3)
        self.assertEqual(episode["start_reason"], "connection_window")
        self.assertEqual(episode["end_time"], 4)
        self.assertEqual(episode["duration"], 1)
        self.assertEqual(episode["status"], "drained")
        self.assertEqual(
            episode["dominant_competitor_at_start"]["stream_id"],
            1,
        )
        self.assertEqual(
            episode["dominant_competitor_at_start"]["consumed_bytes"],
            65535,
        )
        self.assertEqual(blocking["cause_counts"]["connection_window"], 1)

    def test_diagnostic_view_returns_competition(self):
        view = diagnose(
            self.result.event_records,
            stream_id=3,
            start_time=3,
            end_time=4,
            blocking_report=self.result.blocking_report,
        )
        blocked_point = view["timeline"][0]
        self.assertTrue(blocked_point["blocked"])
        self.assertEqual(blocked_point["blocking_reason"], "connection_window")
        self.assertEqual(blocked_point["stream_window"], 65535)
        self.assertEqual(blocked_point["connection_window"], 0)
        self.assertGreaterEqual(
            blocked_point["connection_consumers"][0]["consumed_bytes"],
            65535,
        )
        self.assertEqual(len(view["blocking_episodes"]), 1)

    def test_stream_window_reason_is_distinguished(self):
        blocked_streams = {
            item["stream_id"]: item["reason"]
            for item in self.result.event_records[-1]["blocked_streams"]
        }
        self.assertEqual(blocked_streams[1], "both")


if __name__ == "__main__":
    unittest.main()
