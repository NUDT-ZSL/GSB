import json
import os
import tempfile
import unittest

from smt.cli import build_parser, main


PARALLEL = """# 注释行
我 爱 猫 ||| i love cats
坏行没有分隔符
我 爱 狗 ||| i love dogs
"""

ALIGN = """1 ||| 0-0 1-1 2-2
2 ||| 0-0 1-1 2-2
"""

MONO = "i love cats\ni love dogs\n"
TEST = "我 爱 猫\n\n我 爱 未知\n"


class CliEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.parallel = os.path.join(self.dir, "p.txt")
        self.align = os.path.join(self.dir, "a.txt")
        self.mono = os.path.join(self.dir, "m.txt")
        self.test = os.path.join(self.dir, "t.txt")
        self.snap = os.path.join(self.dir, "s.json")
        self.out = os.path.join(self.dir, "o.json")
        for path, content in [
            (self.parallel, PARALLEL),
            (self.align, ALIGN),
            (self.mono, MONO),
            (self.test, TEST),
        ]:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)

    def tearDown(self):
        self.tmp.cleanup()

    def _base_args(self, command):
        return [
            command,
            "--parallel", self.parallel,
            "--alignment", self.align,
            "--mono", self.mono,
            "--snapshot", self.snap,
        ]

    def test_train_then_decode_reports_partial_and_continues(self):
        rc_train = main(self._base_args("train"))
        self.assertEqual(rc_train, 0)
        args = self._base_args("decode") + [
            "--test", self.test, "--output", self.out,
            "--beam-size", "5", "--nbest", "2",
        ]
        rc = main(args)
        self.assertEqual(rc, 1)
        with open(self.out, encoding="utf-8") as handle:
            report = json.load(handle)
        self.assertEqual(report["summary"]["total"], 3)
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertEqual(report["summary"]["partial"], 1)
        self.assertEqual(report["summary"]["success"], 1)

    def test_stale_snapshot_decode_refused(self):
        main(self._base_args("train"))
        with open(self.parallel, "a", encoding="utf-8") as handle:
            handle.write("猫 ||| cat\n")
        args = self._base_args("decode") + [
            "--test", self.test, "--output", self.out,
        ]
        rc = main(args)
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(self.out))

    def test_crosscheck_passes_on_tiny_corpus(self):
        main(self._base_args("train"))
        args = self._base_args("crosscheck") + [
            "--test", self.test, "--output", self.out,
            "--beam-size", "10", "--nbest", "2",
        ]
        rc = main(args)
        self.assertEqual(rc, 0)
        with open(self.out, encoding="utf-8") as handle:
            report = json.load(handle)
        self.assertTrue(report["passed"])

    def test_parser_requires_subcommand(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args([])


if __name__ == "__main__":
    unittest.main()
