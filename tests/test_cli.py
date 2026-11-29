from __future__ import annotations

import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from parade_engine.cli import main


class CliTests(unittest.TestCase):
    def test_default_command_accepts_demo_options(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            with redirect_stdout(StringIO()):
                exit_code = main(
                    [
                        "--seed",
                        "42",
                        "--output",
                        str(output),
                        "--print",
                        "none",
                    ]
                )
            self.assertEqual(exit_code, 0)
            self.assertTrue(output.exists())
            self.assertGreater(output.stat().st_size, 0)

    def test_validate_command(self) -> None:
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["validate", "--seed", "42", "--compact"]), 0)


if __name__ == "__main__":
    unittest.main()
