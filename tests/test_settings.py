import json
import unittest

from h2_window.core import replay_events
from h2_window.events import MAX_WINDOW_SIZE, load_events_from_text


def _events(*rows):
    return load_events_from_text(
        "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n"
    )


class SettingsRecalculationTests(unittest.TestCase):
    def test_delta_applies_to_open_streams_only(self):
        events = _events(
            {
                "seq": 1,
                "time": 0,
                "type": "SETTINGS",
                "initial_window_size": 100,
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
                "time": 2,
                "type": "HEADERS",
                "stream_id": 3,
                "priority": {"weight": 16},
            },
            {"seq": 4, "time": 3, "type": "DATA", "stream_id": 1, "length": 60},
            {"seq": 5, "time": 4, "type": "DATA", "stream_id": 3, "length": 20},
            {"seq": 6, "time": 5, "type": "RST_STREAM", "stream_id": 3},
            {
                "seq": 7,
                "time": 6,
                "type": "WINDOW_UPDATE",
                "stream_id": 1,
                "increment": 50,
            },
            {
                "seq": 8,
                "time": 7,
                "type": "SETTINGS",
                "initial_window_size": 200,
            },
            {
                "seq": 9,
                "time": 8,
                "type": "SETTINGS",
                "initial_window_size": 5,
            },
        )
        result = replay_events(events)
        increase = result.event_records[7]["settings_changes"]
        self.assertEqual(len(increase), 1)
        self.assertEqual(increase[0]["stream_id"], 1)
        self.assertEqual(increase[0]["old_initial_window_size"], 100)
        self.assertEqual(increase[0]["new_initial_window_size"], 200)
        self.assertEqual(increase[0]["requested_delta"], 100)
        self.assertEqual(increase[0]["before"], 90)
        self.assertEqual(increase[0]["after"], 190)
        self.assertEqual(increase[0]["applied_delta"], 100)
        self.assertFalse(increase[0]["clamped"])

        decrease = result.event_records[8]["settings_changes"]
        self.assertEqual(len(decrease), 1)
        self.assertEqual(decrease[0]["before"], 190)
        self.assertEqual(decrease[0]["after"], 0)
        self.assertEqual(decrease[0]["applied_delta"], -190)
        self.assertTrue(decrease[0]["clamped"])
        self.assertEqual(decrease[0]["clamp_reason"], "zero_floor")

        closed_stream = next(
            item
            for item in result.window_catalog["streams"]
            if item["stream_id"] == 3
        )
        self.assertFalse(closed_stream["open"])
        self.assertEqual(closed_stream["send_window"], 80)

    def test_settings_increase_never_exceeds_protocol_ceiling(self):
        events = _events(
            {
                "seq": 1,
                "time": 0,
                "type": "SETTINGS",
                "initial_window_size": MAX_WINDOW_SIZE - 100,
            },
            {"seq": 2, "time": 1, "type": "HEADERS", "stream_id": 1},
            {
                "seq": 3,
                "time": 2,
                "type": "WINDOW_UPDATE",
                "stream_id": 1,
                "increment": 100,
            },
            {
                "seq": 4,
                "time": 3,
                "type": "SETTINGS",
                "initial_window_size": MAX_WINDOW_SIZE - 50,
            },
        )
        result = replay_events(events)
        change = result.event_records[-1]["settings_changes"][0]
        self.assertEqual(change["before"], MAX_WINDOW_SIZE)
        self.assertEqual(change["after"], MAX_WINDOW_SIZE)
        self.assertTrue(change["clamped"])
        self.assertEqual(change["clamp_reason"], "protocol_ceiling")
        self.assertEqual(change["applied_delta"], 0)


if __name__ == "__main__":
    unittest.main()
