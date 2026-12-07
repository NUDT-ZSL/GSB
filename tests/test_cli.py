import unittest
from contextlib import redirect_stdout
from io import StringIO

from tomato_edit.cli import main

from ._util import make_temp


class CLITest(unittest.TestCase):
    def test_generate_run_verify_inspect_regen(self):
        work = make_temp(self)
        data = work / "data"
        run = work / "run"
        self.assertEqual(
            main(
                [
                    "generate",
                    "--out",
                    str(data),
                    "--scenario",
                    "slow",
                    "--seed",
                    "4242",
                    "--frames",
                    "8",
                    "--width",
                    "160",
                    "--height",
                    "120",
                    "--overwrite",
                ]
            ),
            0,
        )
        self.assertEqual(
            main(
                [
                    "run",
                    "--data",
                    str(data / "slow"),
                    "--out",
                    str(run),
                    "--overwrite",
                ]
            ),
            0,
        )
        self.assertEqual(
            main(
                [
                    "verify",
                    "--run",
                    str(run),
                    "--data",
                    str(data / "slow"),
                ]
            ),
            0,
        )
        with redirect_stdout(StringIO()):
            self.assertEqual(
                main(["inspect", "--run", str(run), "--frame", "4", "--json"]),
                0,
            )
        self.assertEqual(
            main(
                [
                    "regen",
                    "--run",
                    str(run),
                    "--start",
                    "3",
                    "--end",
                    "5",
                    "--data",
                    str(data / "slow"),
                ]
            ),
            0,
        )


if __name__ == "__main__":
    unittest.main()
