from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from main import main


class CliTests(unittest.TestCase):
    def test_generate_validate_and_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = root / "first"
            second = root / "second"
            run_dir = root / "run"
            self.assertEqual(
                main(
                    [
                        "generate",
                        "--seed",
                        "77",
                        "--request-count",
                        "8",
                        "--time-horizon",
                        "3",
                        "--peak",
                        "1:transport:2",
                        "--output",
                        str(first),
                    ]
                ),
                0,
            )
            self.assertEqual(
                main(
                    [
                        "generate",
                        "--seed",
                        "77",
                        "--request-count",
                        "8",
                        "--time-horizon",
                        "3",
                        "--peak",
                        "1:transport:2",
                        "--output",
                        str(second),
                    ]
                ),
                0,
            )
            for filename in (
                "model_manifest.json",
                "model_graph.json",
                "requests.json",
                "events.json",
            ):
                self.assertEqual(
                    (first / filename).read_text(encoding="utf-8"),
                    (second / filename).read_text(encoding="utf-8"),
                )

            graph_path = root / "graph.json"
            self.assertEqual(
                main(
                    [
                        "validate",
                        "--catalog",
                        str(first / "model_manifest.json"),
                        "--output",
                        str(graph_path),
                    ]
                ),
                0,
            )
            graph = json.loads(graph_path.read_text(encoding="utf-8"))
            self.assertEqual(graph["validation"]["status"], "ok")

            self.assertEqual(
                main(
                    [
                        "run",
                        "--catalog",
                        str(first / "model_manifest.json"),
                        "--requests",
                        str(first / "requests.json"),
                        "--events",
                        str(first / "events.json"),
                        "--output",
                        str(run_dir),
                    ]
                ),
                0,
            )
            report = json.loads(
                (run_dir / "run_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["audit"]["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
