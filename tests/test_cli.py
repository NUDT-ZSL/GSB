import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payclear_inspect import cli, manifest


class CliTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="payclear-cli-")
        self.batch_id = "batch_seed20261129"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_generate_run_report_chain(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(
                cli.main(["generate", "--root", self.root]), 0
            )
            self.assertEqual(
                cli.main(["run", "--root", self.root,
                          "--batch-id", self.batch_id]), 0
            )
            self.assertEqual(
                cli.main(["report", "--root", self.root,
                          "--batch-id", self.batch_id]), 0
            )
        self.assertTrue(
            os.path.exists(
                manifest.manifest_path(self.root, self.batch_id)
            )
        )
        self.assertTrue(
            os.path.exists(
                manifest.report_text_path(self.root, self.batch_id)
            )
        )

    def test_interrupted_cli_run_resumes(self):
        with redirect_stdout(io.StringIO()):
            cli.main(["generate", "--root", self.root])
            with self.assertRaises(RuntimeError):
                cli.main([
                    "run", "--root", self.root,
                    "--batch-id", self.batch_id,
                    "--crash-after", "3",
                ])
            self.assertEqual(
                len(store_completed(self.root, self.batch_id)), 3
            )
            cli.main([
                "run", "--root", self.root,
                "--batch-id", self.batch_id,
                "--max-files", "2",
            ])
            self.assertEqual(
                len(store_completed(self.root, self.batch_id)), 5
            )
            cli.main([
                "run", "--root", self.root,
                "--batch-id", self.batch_id,
            ])
            self.assertEqual(
                len(store_completed(self.root, self.batch_id)), 8
            )
            # 再次运行不会重复处理任何文件
            code = cli.main([
                "run", "--root", self.root,
                "--batch-id", self.batch_id,
            ])
        self.assertEqual(code, 0)


def store_completed(root, batch_id):
    from payclear_inspect import store

    return store.completed_files(root, batch_id)


if __name__ == "__main__":
    unittest.main()
