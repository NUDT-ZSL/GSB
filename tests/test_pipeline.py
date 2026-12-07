import json
import os
import shutil
import tempfile
import unittest

from manuscript_lemma.alignment import align_tokens
from manuscript_lemma.errors import FormatError, InputMissing
from manuscript_lemma.morphology import normalize_form, segment_form
from manuscript_lemma.parsing import (
    parse_manuscript,
    parse_rules,
    parse_samples,
    parse_variants,
    parse_versions,
)
from manuscript_lemma.persistence import (
    check_versions,
    query_records,
    read_mapping,
    read_review,
    write_outputs,
)
from manuscript_lemma.pipeline import run_pipeline

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")


def load_inputs():
    tokens, _ = parse_manuscript(os.path.join(DATA, "manuscript.txt"))
    versions = parse_versions(os.path.join(DATA, "versions.tsv"))
    variants = parse_variants(os.path.join(DATA, "variants.tsv"))
    rules = parse_rules(os.path.join(DATA, "rules.tsv"))
    samples = parse_samples(os.path.join(DATA, "samples.tsv"))
    return tokens, versions, variants, rules, samples


class ParsingAlignmentTests(unittest.TestCase):
    def test_align_and_unaligned(self):
        tokens, versions, *_ = load_inputs()
        aligned, unaligned = align_tokens(tokens, versions)
        self.assertEqual(len(aligned), 13)
        self.assertEqual(len(unaligned), 2)
        reasons = {item["form"]: item["align_reason"] for item in unaligned}
        self.assertEqual(reasons["幽灵词"], "PAGE_NOT_IN_VERSION")
        self.assertEqual(reasons["缺页词"], "MISSING_PAGE")
        for item in unaligned:
            self.assertEqual(item["align_status"], "unaligned")
            self.assertTrue(item["source_lineno"])

    def test_missing_file(self):
        with self.assertRaises(InputMissing):
            parse_versions(os.path.join(DATA, "absent.tsv"))

    def test_bad_format(self):
        path = os.path.join(tempfile.mkdtemp(), "bad.tsv")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("a\tb\n")
        with self.assertRaises(FormatError):
            parse_versions(path)


class MorphologyTests(unittest.TestCase):
    def setUp(self):
        _, _, self.variants, self.rules, _ = load_inputs()

    def test_variant_normalization(self):
        normalized, hits = normalize_form("聲音", self.variants)
        self.assertEqual(normalized, "声音")
        self.assertEqual(hits[0]["rule_id"], "V01")

    def test_abbreviation_expansion(self):
        result = segment_form("碑", self.variants, self.rules)
        self.assertEqual(result["full_form"], "纪念碑")
        self.assertEqual(result["segments"][0]["expansion_rule_id"], "R-ABBR-01")

    def test_prefix_suffix_segmentation(self):
        result = segment_form("反作用", self.variants, self.rules)
        kinds = [seg["kind"] for seg in result["segments"]]
        self.assertEqual(kinds, ["prefix", "stem"])
        self.assertEqual(result["full_form"], "作用")

        result = segment_form("編輯者", self.variants, self.rules)
        kinds = [seg["kind"] for seg in result["segments"]]
        self.assertEqual(kinds, ["stem", "suffix"])
        self.assertEqual(result["normalized_form"], "编辑者")
        self.assertEqual(
            [seg["rule_id"] for seg in result["segments"]],
            ["STEM-PLAIN", "R-SUF-02"],
        )

    def test_unsegmented_kept_whole(self):
        result = segment_form("碑刻", self.variants, self.rules)
        self.assertEqual(len(result["segments"]), 1)
        self.assertEqual(result["segments"][0]["kind"], "unsegmented")
        self.assertEqual(result["segments"][0]["text"], "碑刻")

    def test_suffix_after_abbreviation(self):
        result = segment_form("碑文", self.variants, self.rules)
        self.assertEqual(
            [seg["kind"] for seg in result["segments"]], ["stem", "suffix"]
        )
        self.assertEqual(result["full_form"], "纪念碑")


class ScoringConstraintTests(unittest.TestCase):
    def setUp(self):
        self.result = run_pipeline(*load_inputs())
        self.records = {r["token_id"]: r for r in self.result["records"]}

    def test_candidates_keep_multiple_when_close(self):
        record = self.records["T006"]
        self.assertTrue(record["ambiguous"])
        self.assertEqual(record["retained_lemmas"], ["纪念碑", "碑刻"])
        self.assertEqual(
            record["version_constraint"]["assigned_lemma"], "纪念碑"
        )

    def test_version_constraint_wins_and_conflict_logged(self):
        record = self.records["T006"]
        conflict_types = {c["type"] for c in record["conflicts"]}
        self.assertIn("context_vs_version", conflict_types)
        self.assertEqual(record["status"], "ambiguous")

    def test_same_stage_distinct_entries_never_merged(self):
        stage_two = [
            r for r in self.result["records"] if r["stage"] == "S2"
        ]
        assigned = {r["entry_id"]: r["version_constraint"]["assigned_lemma"]
                    for r in stage_two}
        self.assertEqual(assigned["E001"], "纪念碑")
        self.assertEqual(assigned["E006"], "碑刻")
        for record in stage_two:
            blocked = record["version_constraint"]["blocked_same_stage_lemmas"]
            if record["entry_id"] == "E001":
                self.assertIn("碑刻", blocked)

    def test_cross_stage_same_entry_merges(self):
        forms = {}
        for record in self.result["records"]:
            if record["entry_id"] == "E001":
                forms[record["stage"]] = record["original_form"]
        self.assertEqual(forms, {"S1": "紀念碑", "S2": "碑", "S3": "碑文"})

    def test_ambiguous_review_persists_candidates(self):
        review_ids = {item["token_id"] for item in self.result["review"]}
        self.assertEqual(review_ids, {"T006", "T011"})
        for item in self.result["review"]:
            self.assertGreaterEqual(len(item["retained_lemmas"]), 2)


class EvaluationTests(unittest.TestCase):
    def test_accuracy_and_categories(self):
        evaluation = run_pipeline(*load_inputs())["evaluation"]
        self.assertEqual(evaluation["accuracy"], 1.0)
        self.assertEqual(evaluation["evaluated"], 9)
        self.assertEqual(evaluation["uncovered_count"], 2)
        for category in ("variant", "abbreviation", "affix"):
            bucket = evaluation["by_category"][category]
            self.assertEqual(
                bucket["evaluated"],
                bucket["correct"] + bucket["errors"],
            )
        reasons = {item["form"]: item["reason"] for item in evaluation["uncovered"]}
        self.assertEqual(reasons["幽灵词"], "UNALIGNED_FORM")
        self.assertEqual(reasons["未知形"], "UNSEEN_FORM")

    def test_error_listed_on_wrong_merge(self):
        tokens, versions, variants, rules, samples = load_inputs()
        samples = list(samples)
        samples[0] = dict(samples[0], lemma="声音")
        evaluation = run_pipeline(
            tokens, versions, variants, rules, samples
        )["evaluation"]
        self.assertLess(evaluation["accuracy"], 1.0)
        self.assertEqual(evaluation["errors"][0]["form"], "紀念碑")
        self.assertEqual(evaluation["uncovered_count"], 2)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "out")
        tokens, versions, variants, rules, samples = load_inputs()
        self.versions_path = os.path.join(DATA, "versions.tsv")
        result = run_pipeline(tokens, versions, variants, rules, samples)
        self.result = result
        write_outputs(
            self.out,
            result,
            {
                "manuscript": os.path.join(DATA, "manuscript.txt"),
                "versions": self.versions_path,
                "variants": os.path.join(DATA, "variants.tsv"),
                "rules": os.path.join(DATA, "rules.tsv"),
                "samples": os.path.join(DATA, "samples.tsv"),
            },
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_roundtrip_and_rerun_identical(self):
        records = read_mapping(self.out)
        self.assertEqual(
            [r["token_id"] for r in records],
            [r["token_id"] for r in self.result["records"]],
        )
        review = read_review(self.out)
        self.assertEqual(len(review), len(self.result["review"]))

        second = os.path.join(self.tmp, "out2")
        tokens2, versions2, variants2, rules2, samples2 = load_inputs()
        result2 = run_pipeline(tokens2, versions2, variants2, rules2, samples2)
        write_outputs(second, result2, {"versions": self.versions_path})
        for name in (
            "mapping.jsonl", "ambiguity_review.jsonl",
            "aligned_input.tsv", "segmentation.tsv", "evaluation.json",
        ):
            with open(os.path.join(self.out, name), "rb") as handle:
                first = handle.read()
            with open(os.path.join(second, name), "rb") as handle:
                self.assertEqual(handle.read(), first)

    def test_query_filters(self):
        hits = query_records(self.out, stage="S2", lemma="纪念碑")
        self.assertEqual([r["token_id"] for r in hits], ["T006"])

    def test_version_replacement_flags_recheck(self):
        changed_path = os.path.join(self.tmp, "versions.tsv")
        with open(self.versions_path, encoding="utf-8") as src:
            content = src.read()
        content = content.replace(
            "S3\tp05\t1\tE001\t纪念碑",
            "S3\tp05\t1\tE001\t碑刻",
        )
        with open(changed_path, "w", encoding="utf-8") as dst:
            dst.write(content)
        report = check_versions(self.out, changed_path)
        self.assertTrue(report["versions_changed"])
        self.assertEqual(
            [item["token_id"] for item in report["recheck_items"]], ["T011"]
        )

    def test_manifest_json_valid(self):
        with open(os.path.join(self.out, "run_manifest.json"), encoding="utf-8") as h:
            manifest = json.load(h)
        self.assertIn("inputs", manifest)
        self.assertEqual(manifest["record_count"], 13)


if __name__ == "__main__":
    unittest.main()

