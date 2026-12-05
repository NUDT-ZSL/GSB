import json
import unittest

from h2_window.errors import BusinessError
from h2_window.events import MAX_WINDOW_SIZE, load_events_from_text


def _stream(*rows):
    return "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n"


class LoaderValidationTests(unittest.TestCase):
    def test_missing_time_is_stable_error(self):
        text = _stream({"seq": 1, "type": "SETTINGS", "max_frame_size": 16384})
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_MISSING_FIELD")

    def test_non_positive_window_update_is_rejected(self):
        text = _stream(
            {"seq": 1, "time": 0, "type": "HEADERS", "stream_id": 1},
            {"seq": 2, "time": 1, "type": "WINDOW_UPDATE", "stream_id": 1, "increment": 0},
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_NON_POSITIVE_INCREMENT")

    def test_update_before_headers_is_rejected(self):
        text = _stream(
            {"seq": 1, "time": 0, "type": "WINDOW_UPDATE", "stream_id": 3, "increment": 10},
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_STREAM_UNKNOWN")

    def test_settings_above_protocol_limit_is_rejected(self):
        text = _stream(
            {
                "seq": 1,
                "time": 0,
                "type": "SETTINGS",
                "initial_window_size": MAX_WINDOW_SIZE + 1,
            },
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_PROTOCOL_LIMIT")

    def test_data_requires_length(self):
        text = _stream(
            {"seq": 1, "time": 0, "type": "HEADERS", "stream_id": 1},
            {"seq": 2, "time": 1, "type": "DATA", "stream_id": 1},
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_MISSING_FIELD")

    def test_zero_stream_headers_and_bad_priority_are_rejected(self):
        zero = _stream({"seq": 1, "time": 0, "type": "HEADERS", "stream_id": 0})
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(zero)
        self.assertEqual(captured.exception.code, "E_INVALID_STREAM_ID")

        bad_priority = _stream(
            {
                "seq": 1,
                "time": 0,
                "type": "HEADERS",
                "stream_id": 1,
                "priority": {"weight": 300},
            }
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(bad_priority)
        self.assertEqual(captured.exception.code, "E_INVALID_PRIORITY")

    def test_closed_stream_cannot_receive_more_updates(self):
        text = _stream(
            {"seq": 1, "time": 0, "type": "HEADERS", "stream_id": 1},
            {"seq": 2, "time": 1, "type": "RST_STREAM", "stream_id": 1},
            {
                "seq": 3,
                "time": 2,
                "type": "WINDOW_UPDATE",
                "stream_id": 1,
                "increment": 10,
            },
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_STREAM_CLOSED")

    def test_time_must_be_non_decreasing(self):
        text = _stream(
            {"seq": 1, "time": 5, "type": "HEADERS", "stream_id": 1},
            {"seq": 2, "time": 4, "type": "DATA", "stream_id": 1, "length": 1},
        )
        with self.assertRaises(BusinessError) as captured:
            load_events_from_text(text)
        self.assertEqual(captured.exception.code, "E_TIME_REGRESSION")


if __name__ == "__main__":
    unittest.main()
