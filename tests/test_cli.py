import contextlib
import io
import json
import tempfile
import unittest

from gateway_router.cli import main


class CliTests(unittest.TestCase):
    def test_demo_returns_zero_and_emits_valid_json(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = main(["demo"])
        self.assertEqual(status, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["acceptance"]["passed"])
        self.assertIn("RESULT: PASS", stderr.getvalue())
        self.assertEqual(
            payload["initial"]["decisions"]["7001"]["status"], "ROUTED"
        )

    def test_build_samples_writes_fixture_files(self):
        with tempfile.TemporaryDirectory() as directory:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                status = main(
                    ["build-samples", "--outdir", directory, "--seed", "42"]
                )
            self.assertEqual(status, 0)
            payload = json.loads(stdout.getvalue())
            for path in payload["files"].values():
                self.assertTrue(path.endswith(".json"))


if __name__ == "__main__":
    unittest.main()
