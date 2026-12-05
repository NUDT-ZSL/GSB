import json
import unittest

from h2_window.core import replay_events
from h2_window.errors import BusinessError
from h2_window.events import MAX_WINDOW_SIZE, load_events_from_text


def _events(*rows):
    return load_events_from_text(
        "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n"
    )


class WindowScheduleTests(unittest.TestCase):
    def test_frame_is_limited_by_max_frame_size(self):
        events = _events(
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
            {"seq": 3, "time": 2, "type": "DATA", "stream_id": 1, "length": 40000},
        )
        result = replay_events(events)
        event = result.event_records[-1]
        self.assertEqual(event["frame_lengths"], [16384, 16384, 7232])
        self.assertEqual(event["stream"]["after"], 25535)
        self.assertEqual(event["connection"]["after"], 65535 - 40000)
        self.assertEqual(result.summary["sent_bytes"], 40000)

    def test_stream_window_block_and_replenish(self):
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
            {"seq": 3, "time": 2, "type": "DATA", "stream_id": 1, "length": 150},
            {
                "seq": 4,
                "time": 3,
                "type": "WINDOW_UPDATE",
                "stream_id": 1,
                "increment": 100,
            },
        )
        result = replay_events(events)
        blocked_event = result.event_records[2]
        self.assertEqual(blocked_event["frame_lengths"], [100])
        self.assertEqual(blocked_event["blocked_streams"][0]["reason"], "stream_window")
        self.assertEqual(blocked_event["blocked_streams"][0]["unemitted_frames"], 1)
        self.assertEqual(blocked_event["limiting_level"], "stream")
        replenished = result.event_records[3]
        self.assertEqual(replenished["frame_lengths"], [50])
        self.assertEqual(replenished["stream"]["after"], 50)
        self.assertEqual(replenished["connection"]["after"], 65385)

    def test_window_update_overflow_is_stable(self):
        events = _events(
            {"seq": 1, "time": 0, "type": "HEADERS", "stream_id": 1},
            {
                "seq": 2,
                "time": 1,
                "type": "WINDOW_UPDATE",
                "stream_id": 1,
                "increment": MAX_WINDOW_SIZE,
            },
        )
        with self.assertRaises(BusinessError) as captured:
            replay_events(events)
        self.assertEqual(captured.exception.code, "E_WINDOW_OVERFLOW")

    def test_windows_never_negative_or_above_protocol_limit(self):
        events = _events(
            {
                "seq": 1,
                "time": 0,
                "type": "SETTINGS",
                "initial_window_size": MAX_WINDOW_SIZE - 5,
                "max_frame_size": 16384,
            },
            {"seq": 2, "time": 1, "type": "HEADERS", "stream_id": 1},
            {
                "seq": 3,
                "time": 2,
                "type": "WINDOW_UPDATE",
                "stream_id": 1,
                "increment": 10,
            },
        )
        with self.assertRaises(BusinessError) as captured:
            replay_events(events)
        self.assertEqual(captured.exception.code, "E_WINDOW_OVERFLOW")

    def test_zero_length_data_is_an_empty_frame_no_op(self):
        events = _events(
            {"seq": 1, "time": 0, "type": "HEADERS", "stream_id": 1},
            {"seq": 2, "time": 1, "type": "DATA", "stream_id": 1, "length": 0},
        )
        result = replay_events(events)
        event = result.event_records[-1]
        self.assertEqual(event["frame_lengths"], [])
        self.assertEqual(event["stream"]["after"], 65535)
        self.assertEqual(event["pending"], {"1": 0})


if __name__ == "__main__":
    unittest.main()
