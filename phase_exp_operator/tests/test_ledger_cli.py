import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _path import ROOT  # noqa: F401
from phase_exp.cli import main
from phase_exp.ledger import ErrorLedger


class TestCliAndLedger(unittest.TestCase):
    def test_full_cli_flow_and_edge_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            out = root / "output"

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["generate", "--data-dir", str(data), "--seed", "7",
                           "--n-normal", "60", "--n-boundary", "12", "--n-period", "9"])
            self.assertEqual(rc, 0)
            self.assertTrue((data / "edges.csv").exists())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["validate", "--data-dir", str(data)])
            self.assertEqual(rc, 0)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["run", "--data-dir", str(data), "--output-dir", str(out),
                           "--bits", "6", "--chunk-size", "16", "--cap", "1e-8"])
            self.assertEqual(rc, 0)
            self.assertIn("run_id=", buf.getvalue())

            ledger = ErrorLedger(out)
            runs = ledger.list_runs()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["kind"], "single")
            run_dir = Path(runs[0]["artifacts"]["run_dir"])
            for name in ("normalized_phases.csv", "reduction.csv", "blocks.csv",
                         "edge_blocks.csv", "edge_errors.csv", "block_metrics.csv",
                         "error_summary.json", "report.md"):
                self.assertTrue((run_dir / name).exists(), name)
            summary = json.loads((run_dir / "error_summary.json").read_text("utf-8"))
            self.assertEqual(summary["config"]["table_bits"], 6)
            self.assertEqual(summary["coverage"]["blocks_partition_edges"], True)

            # 从 edge_ledger 取一条边做回查
            edge_records = [json.loads(line) for line in
                            (out / "edge_ledger.jsonl").read_text("utf-8").splitlines()]
            self.assertEqual(len(edge_records), summary["n_edges"])
            edge_id = edge_records[0]["edge_id"]
            queried = ledger.query_edge(edge_id)
            self.assertEqual(len(queried), 1)
            self.assertEqual(queried[0]["combo_id"], "b6_c16")
            self.assertIn("abs_err", queried[0])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["query-edge", "--data-dir", str(data), "--output-dir", str(out),
                           "--edge", edge_id])
            self.assertEqual(rc, 0)
            self.assertIn(edge_id, buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["benchmark", "--data-dir", str(data), "--output-dir", str(out),
                            "--bits", "5,6,8", "--chunks", "8,32", "--cap", "1e-8"])
            self.assertEqual(rc, 0)
            grid = (out / "runs").glob("bench_*/grid_results.csv")
            grid_path = next(grid)
            lines = grid_path.read_text("utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1 + 3 * 2)
            rec_path = grid_path.parent / "recommendation.json"
            rec = json.loads(rec_path.read_text("utf-8"))
            self.assertTrue(rec["feasible_under_cap"])
            self.assertIn(rec["table_bits"], (5, 6, 8))
            self.assertIn(rec["chunk_size"], (8, 32))

            # 回查现在能看到 single + benchmark 多配置记录
            records = ledger.query_edge(edge_id)
            self.assertGreater(len(records), 1)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["ledger-list", "--output-dir", str(out)])
            self.assertEqual(rc, 0)
            self.assertIn("bench_", buf.getvalue())

    def test_validate_bad_bundle_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "nodes.txt").write_text("N0\n", encoding="utf-8")
            (data / "edges.csv").write_text(
                "edge_id,src,dst,weight\nE1,N0,N0,-1\n", encoding="utf-8")
            (data / "phases.csv").write_text(
                "edge_id,phase,kind,truth_m,truth_offset,truth_k,truth_note\n"
                "E1,inf,normal,,,,\n", encoding="utf-8")
            rc = main(["validate", "--data-dir", str(data)])
            self.assertEqual(rc, 1)

    def test_script_entrypoint_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, str(ROOT / "run.py"), "generate",
                 "--data-dir", str(Path(tmp) / "data"), "--n-normal", "10",
                 "--n-boundary", "0", "--n-period", "0"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue((Path(tmp) / "data" / "edges.csv").exists())


if __name__ == "__main__":
    unittest.main()
