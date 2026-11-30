from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from mcts_workbench.server import make_server

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable
SAMPLE = ROOT / "samples" / "mini_tactics.json"


class CliTests(unittest.TestCase):
    def test_validate_command(self) -> None:
        completed = subprocess.run(
            [PYTHON, "-m", "mcts_workbench", "validate", str(SAMPLE)],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["candidate_count"], 6)

    def test_search_command_writes_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "search.json"
            completed = subprocess.run(
                [
                    PYTHON,
                    "-m",
                    "mcts_workbench",
                    "search",
                    str(SAMPLE),
                    "--budget",
                    "24",
                    "--max-children",
                    "3",
                    "--seed",
                    "11",
                    "--out",
                    str(output),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["completed_simulations"], 24)
            self.assertEqual(payload["config"]["seed"], 11)


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = make_server("127.0.0.1", 0, ROOT / "samples")
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_static_and_search_api(self) -> None:
        with urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as response:
            html = response.read().decode("utf-8")
        self.assertIn("MCTS REVIEW", html)

        payload = json.dumps(
            {
                "sample": "mini_tactics.json",
                "budget": 20,
                "max_children": 3,
                "seed": 8,
                "repeats": 2,
                "budgets": [4, 8, 20],
            }
        ).encode("utf-8")
        request = Request(
            f"http://127.0.0.1:{self.port}/api/search",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["result"]["summary"]["completed_simulations"], 20)
        self.assertTrue(
            data["review_analysis"]["repeatability"]["strict_bitwise_equal"]
        )
        self.assertEqual(
            data["report"]["recommendation"]["move"],
            data["result"]["ranking"][0]["move"],
        )

    def test_font_asset_is_local(self) -> None:
        with urlopen(
            f"http://127.0.0.1:{self.port}/fonts/NotoSansSC-subset.woff2",
            timeout=5,
        ) as response:
            body = response.read()
        self.assertGreater(len(body), 10_000)
        self.assertEqual(body[:4], b"wOF2")


if __name__ == "__main__":
    unittest.main()
