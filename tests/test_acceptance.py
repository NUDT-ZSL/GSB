# 验收测试：按生成器内嵌真值核对步骤事件与冲突类别；
# 缺前置变形、引用缺失与非法变形样本检验归因分支；全正确样本须无冲突。
import json
import os
import shutil
import tempfile
import unittest

from solution_reviewer import generator, store
from solution_reviewer.pipeline import review_solution
from solution_reviewer.rules import load_rule_tables

RULES = load_rule_tables(None)


def review(sample):
    return review_solution(sample.problem, sample.solution, RULES)


class TestCleanSamples(unittest.TestCase):
    def test_clean_samples_have_no_conflicts(self):
        samples = generator.generate_samples(seed=7, count=6)
        for sample in samples:
            result = review(sample)
            self.assertEqual(result["conflicts"], [], sample.solution_id)
            self.assertEqual(result["review_items"], [], sample.solution_id)

    def test_step_events_match_truth(self):
        samples = generator.generate_samples(seed=7, count=6)
        for sample in samples:
            result = review(sample)
            got = [(e["step_index"], e["step_type"], tuple(e["referenced_steps"]))
                   for e in result["step_events"]]
            want = [(e["step_index"], e["step_type"], tuple(e["referenced_steps"]))
                    for e in sample.truth["step_events"]]
            self.assertEqual(got, want, sample.solution_id)


class TestConflictAttribution(unittest.TestCase):
    def _result(self, *mutations):
        sample = generator.generate_samples(seed=11, count=1, inject={0: list(mutations)})[0]
        return sample, review(sample)

    def test_missing_prerequisite(self):
        sample, result = self._result("missing_prerequisite")
        cats = [c["category"] for c in result["conflicts"]]
        self.assertEqual(cats, ["MISSING_PREREQUISITE"])
        self.assertEqual(result["conflicts"][0]["step_index"],
                         sample.truth["conflicts"][0]["step_index"])

    def test_missing_ref(self):
        _, result = self._result("missing_ref")
        cats = [c["category"] for c in result["conflicts"]]
        self.assertEqual(cats, ["REF_MISSING_STEP"])

    def test_unknown_symbol(self):
        _, result = self._result("unknown_symbol")
        cats = [c["category"] for c in result["conflicts"]]
        self.assertEqual(cats, ["REF_UNKNOWN_SYMBOL"])

    def test_illegal_operation(self):
        _, result = self._result("illegal_op")
        kinds = [(c["category"], c.get("rule_id")) for c in result["conflicts"]]
        self.assertEqual(kinds, [("ILLEGAL_OPERATION", "OP-SYNC")])

    def test_review_items(self):
        _, result = self._result("ambiguous_bracket")
        codes = [i["reason_code"] for i in result["review_items"]]
        self.assertEqual(codes, ["UNMATCHED_BRACKET"])
        _, result = self._result("ambiguous_exponent")
        codes = [i["reason_code"] for i in result["review_items"]]
        self.assertEqual(codes, ["EXP_OR_SUBSCRIPT"])
        _, result = self._result("no_verb")
        codes = [i["reason_code"] for i in result["review_items"]]
        self.assertEqual(codes, ["MISSING_OPERATION_VERB"])


class TestAnnotation(unittest.TestCase):
    def test_clean_steps_char_identical(self):
        sample = generator.generate_samples(seed=11, count=1, inject={0: ["illegal_op"]})[0]
        result = review(sample)
        draft = result["annotated_draft"]
        lines = sample.solution.splitlines(keepends=True)
        for line in (lines[0], lines[2], lines[3], lines[4]):
            self.assertIn(line, draft)
        self.assertIn("⟦批注|步骤2|ILLEGAL_OPERATION|", draft)

    def test_review_item_cross_reference(self):
        sample = generator.generate_samples(seed=11, count=1, inject={0: ["ambiguous_bracket"]})[0]
        result = review(sample)
        item = result["review_items"][0]
        formula = result["formulas"][item["formula_ref"]]
        node_ids = {a["node_id"] for a in formula["ambiguities"]}
        self.assertIn(item["node_id"], node_ids | {""})
        self.assertEqual(item["step_index"], 3)


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rounds_and_diff(self):
        sample = generator.generate_samples(seed=11, count=1, inject={0: ["illegal_op"]})[0]
        r1 = review(sample)
        store.save_record(self.tmp, sample.solution_id, r1)
        fixed = generator.generate_samples(seed=11, count=1)[0]
        r2 = review_solution(sample.problem, fixed.solution, RULES)
        store.save_record(self.tmp, sample.solution_id, r2)
        report = store.diff_rounds(self.tmp, sample.solution_id)
        self.assertEqual(report["prev_round"], 1)
        self.assertEqual(report["curr_round"], 2)
        self.assertEqual(len(report["resolved"]), 1)
        self.assertEqual(report["resolved"][0][1], "ILLEGAL_OPERATION")
        self.assertEqual(report["persisting"], [])
        self.assertEqual(report["added"], [])

    def test_persisting_conflict(self):
        sample = generator.generate_samples(seed=11, count=1, inject={0: ["missing_ref"]})[0]
        result = review(sample)
        store.save_record(self.tmp, sample.solution_id, result)
        store.save_record(self.tmp, sample.solution_id, result)
        report = store.diff_rounds(self.tmp, sample.solution_id)
        self.assertEqual(len(report["persisting"]), 1)
        self.assertEqual(report["resolved"], [])


class TestDeterminism(unittest.TestCase):
    def test_generator_deterministic(self):
        a = generator.generate_samples(seed=99, count=4)
        b = generator.generate_samples(seed=99, count=4)
        self.assertEqual([s.to_dict() for s in a], [s.to_dict() for s in b])


if __name__ == "__main__":
    unittest.main()
