from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hotel_capacity.config import load_config
from hotel_capacity.validation import validate_inputs


ROOT = Path(__file__).resolve().parents[1]


class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(ROOT / "config" / "capacity.json")

    def test_invalid_records_are_rejected_with_reasons(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shifts_path = root / "shifts.json"
            requests_path = root / "requests.jsonl"
            shifts_path.write_text(
                json.dumps(
                    [
                        {
                            "shift_id": "GOOD",
                            "start": "2026-11-15T08:00:00+08:00",
                            "end": "2026-11-15T22:00:00+08:00",
                            "headcount": 2,
                            "skills": ["delivery"],
                        },
                        {
                            "shift_id": "BAD",
                            "start": "2026-11-15T08:00:00+08:00",
                            "end": "2026-11-15T22:00:00+08:00",
                            "headcount": 2,
                            "skills": ["teleport"],
                        },
                    ]
                ),
                encoding="utf-8",
            )
            rows = [
                {
                    "request_id": "R1",
                    "category": "delivery",
                    "arrival_time": "2026-11-15T09:00:00+08:00",
                    "service_minutes": 5,
                    "required_skill": "delivery",
                },
                {
                    "request_id": "R2",
                    "category": "cleaning",
                    "arrival_time": "2026-11-15T09:10:00+08:00",
                    "service_minutes": 20,
                    "required_skill": "cleaning",
                },
                {
                    "request_id": "R3",
                    "category": "delivery",
                    "arrival_time": "2026-11-15T08:30:00+08:00",
                    "service_minutes": 5,
                    "required_skill": "delivery",
                },
                {
                    "request_id": "R4",
                    "category": "unknown",
                    "arrival_time": "2026-11-15T10:00:00+08:00",
                    "service_minutes": 5,
                    "required_skill": "delivery",
                },
            ]
            requests_path.write_text(
                "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )
            result = validate_inputs(
                str(requests_path), str(shifts_path), self.config
            )
        self.assertEqual(len(result.requests), 1)
        self.assertEqual(result.requests[0].request_id, "R1")
        self.assertEqual(result.valid_shift_count, 1)
        self.assertEqual(len(result.rejections), 4)
        self.assertTrue(
            all(item["reason"] for item in result.rejections)
        )
        rejection_ids = {item["record_id"] for item in result.rejections}
        self.assertEqual(rejection_ids, {"BAD", "R2", "R3", "R4"})


if __name__ == "__main__":
    unittest.main()
