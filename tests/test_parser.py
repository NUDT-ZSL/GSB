from __future__ import annotations

import dataclasses
import tempfile
import unittest
from pathlib import Path

from photo_repartition.parser import parse_metadata, replica_id_for_path


class ParserTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

    def _write(self, lines: list[str]) -> Path:
        path = Path(self.temp_dir.name) / "metadata.tsv"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_accepts_valid_records_and_is_immutable(self) -> None:
        path = self._write(
            [
                "archive/2026-01-01/a/camA/shot_000001.jpg|1024|2026-01-01|dir-a",
                "archive/2026-01-01/b/camB/shot_000002.jpg|2048|2026-01-01|dir-b",
            ]
        )

        result = parse_metadata(path)

        self.assertEqual(result.accepted_count, 2)
        self.assertEqual(result.rejected_count, 0)
        self.assertEqual(
            result.accepted[0].replica_id,
            replica_id_for_path("archive/2026-01-01/a/camA/shot_000001.jpg"),
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.accepted[0].size_bytes = 999  # type: ignore[misc]

    def test_collects_rejections_by_line_number_without_aborting(self) -> None:
        path = self._write(
            [
                "",
                "archive/a/shot_1.jpg|100|2026-01-01|dir-a",
                "archive/a/shot_2.jpg|100|2026-01-01",
                "archive/a/shot_3.jpg|zero|2026-01-01|dir-a",
                "archive/a/shot_4.jpg|0|2026-01-01|dir-a",
                "archive/a/shot_5.jpg|-3|2026-01-01|dir-a",
                "archive/a/shot_6.jpg|100||dir-a",
                "   ",
                "archive/a/shot_7.jpg|512|2026-01-01|dir-a",
            ]
        )

        result = parse_metadata(path)

        self.assertEqual(result.accepted_count, 2)
        self.assertEqual(
            [item.line_number for item in result.rejected], [1, 3, 4, 5, 6, 7, 8]
        )
        reasons = {item.line_number: item.reason for item in result.rejected}
        self.assertIn("空行", reasons[1])
        self.assertIn("字段", reasons[3])
        self.assertIn("不是整数", reasons[4])
        self.assertIn("正整数", reasons[5])
        self.assertIn("正整数", reasons[6])
        self.assertIn("字段", reasons[7])
        self.assertIn("空行", reasons[8])


if __name__ == "__main__":
    unittest.main()
