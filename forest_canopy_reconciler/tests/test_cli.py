import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.cli import main
from canopy_kernel.comparison import field_matrix, first_field_difference
from canopy_kernel.generator import DEFAULT_SEED, generate_samples


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir.name)
        cls.sample_paths = generate_samples(cls.root / "samples", seed=DEFAULT_SEED)

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def test_generate_command(self):
        output_dir = self.root / "cli-generated"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(["generate", "-o", str(output_dir), "--seed", str(DEFAULT_SEED)])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue((output_dir / "transaction_log.json").exists())

    def test_reconcile_command_writes_json_and_sqlite(self):
        output_dir = self.root / "output-input"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(
                [
                    "reconcile",
                    "-b",
                    str(self.sample_paths["baseline"]),
                    "-l",
                    str(self.sample_paths["log"]),
                    "-o",
                    str(output_dir),
                ]
            )
        self.assertEqual(code, 0)
        summary = json.loads(stdout.getvalue())
        self.assertEqual(summary["business_code"], "OK")
        for filename in (
            "merged_records.json",
            "field_conflicts.json",
            "manual_confirmation.json",
            "value_sources.json",
            "replay_decisions.json",
            "canopy_reconciliation.db",
        ):
            self.assertTrue((output_dir / filename).exists(), msg=filename)

        conn = sqlite3.connect(output_dir / "canopy_reconciliation.db")
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM merged_records").fetchone()[0], 5)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM manual_confirmations").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM value_sources").fetchone()[0], 13)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM conflict_candidates").fetchone()[0], 4)
            rows = conn.execute(
                "SELECT plot_id, species_id, field_name FROM manual_confirmations ORDER BY plot_id, species_id, field_name"
            ).fetchall()
            self.assertEqual(rows, [("P03", "SP03", "dbh_cm"), ("P04", "SP04", "health_grade")])
        finally:
            conn.close()

    def test_cli_reverse_and_shuffle_produce_same_field_matrix(self):
        matrices = {}
        for order, directory_name, seed in (
            ("input", "output-order-input", None),
            ("reverse", "output-order-reverse", None),
            ("shuffle", "output-order-shuffle", DEFAULT_SEED),
        ):
            output_dir = self.root / directory_name
            argv = [
                "reconcile",
                "-b",
                str(self.sample_paths["baseline"]),
                "-l",
                str(self.sample_paths["log"]),
                "-o",
                str(output_dir),
                "--order",
                order,
            ]
            if seed is not None:
                argv.extend(["--seed", str(seed)])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(argv), 0)
            result = json.loads((output_dir / "merged_records.json").read_text(encoding="utf-8"))
            matrices[order] = field_matrix({"merged_records": result})

        for order in ("reverse", "shuffle"):
            difference = first_field_difference(matrices["input"], matrices[order])
            self.assertIsNone(difference, msg=json.dumps(difference, ensure_ascii=False))

    def test_missing_site_id_returns_business_code_and_nonzero(self):
        bad_log = self.root / "bad-missing-site.json"
        bad_log.write_text(
            json.dumps(
                {
                    "entries": [
                        {
                            "entry_id": "BAD-1",
                            "plot_id": "P99",
                            "species_id": "SP99",
                            "logical_time": 1,
                            "version_vector": {},
                            "changes": {"dbh_cm": 1.0},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "reconcile",
                    "-b",
                    str(self.sample_paths["baseline"]),
                    "-l",
                    str(bad_log),
                    "-o",
                    str(self.root / "bad-output"),
                ]
            )
        self.assertEqual(code, 2)
        error = json.loads(stderr.getvalue())
        self.assertEqual(error["ok"], False)
        self.assertEqual(error["business_code"], "E_SITE_ID_MISSING")

    def test_malformed_entry_returns_log_format_business_code(self):
        bad_log = self.root / "bad-format.json"
        bad_log.write_text(
            json.dumps(
                {
                    "entries": [
                        {
                            "entry_id": "BAD-2",
                            "site_id": "SITE_X",
                            "plot_id": "P99",
                            "species_id": "SP99",
                            "logical_time": 1,
                            "version_vector": {"SITE_X": 1},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "reconcile",
                    "-b",
                    str(self.sample_paths["baseline"]),
                    "-l",
                    str(bad_log),
                    "-o",
                    str(self.root / "bad-format-output"),
                ]
            )
        self.assertEqual(code, 2)
        error = json.loads(stderr.getvalue())
        self.assertEqual(error["business_code"], "E_LOG_FORMAT")


if __name__ == "__main__":
    unittest.main()
