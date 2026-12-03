from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from glass_archive.engine import Workbench
from glass_archive.knowledge import Knowledge
from glass_archive.loaders import load_text_records
from glass_archive.textutil import split_sentences
from glass_archive.tokenizer import ChineseTokenizer


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _source(wb, bundle, record_id, source):
    for record in bundle.records:
        if record["record_id"] == record_id:
            for candidate_source in record["sources"]:
                if candidate_source["source"] == source:
                    return candidate_source
    raise AssertionError(f"source not found: {record_id}/{source}")


def _candidate(source, surface, occurrence_index=0):
    for candidate in source["candidates"]:
        if (
            candidate["surface_form"] == surface
            and candidate["occurrence_index"] == occurrence_index
        ):
            return candidate
    raise AssertionError(f"candidate not found: {surface}/{occurrence_index}")


def _assert_replacements_aligned(testcase, source):
    text = source["text"]
    normalized = source["normalized_text"]
    replacements = source["replacements"]
    rebuilt = []
    cursor = 0
    for index, replacement in enumerate(replacements):
        start = replacement["start"]
        end = replacement["end"]
        testcase.assertEqual(index, replacement["replacement_index"])
        testcase.assertEqual(replacement["original_surface"], text[start:end])
        testcase.assertGreaterEqual(start, cursor)
        rebuilt.append(text[cursor:start])
        rebuilt.append(replacement["replacement"])
        cursor = end
    rebuilt.append(text[cursor:])
    testcase.assertEqual(normalized, "".join(rebuilt))


class TokenOffsetTests(unittest.TestCase):
    def test_sentence_and_token_offsets_align_with_source(self):
        text = "釉料配方中加入钠钙；随后静置。第二句要复核！尾句没有句号"
        knowledge = Knowledge([], [])
        tokenizer = ChineseTokenizer(knowledge)
        sentences = [
            tokenizer.sentence(sentence_text, start, index)
            for index, (sentence_text, start, _end) in enumerate(split_sentences(text))
        ]
        self.assertEqual(text, "".join(sentence.text for sentence in sentences))
        for sentence in sentences:
            self.assertEqual(text[sentence.start : sentence.end], sentence.text)
            self.assertEqual(len(sentence.tokens), len(sentence.pos_sequence))
            for token in sentence.tokens:
                self.assertEqual(sentence.text[token.start : token.end], token.text)
                self.assertEqual(text[token.abs_start : token.abs_end], token.text)
                self.assertEqual(token.end - token.start, len(token.text))
                self.assertGreaterEqual(token.start, 0)
                self.assertLessEqual(token.end, len(sentence.text))


class LoaderTests(unittest.TestCase):
    def test_bracketed_plain_text_is_not_misread_as_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "records.txt"
            path.write_text(
                "[PG-01]\n釉料配方中钠钙作助熔组分。\n[PG-02]\n焊边使用铅锡填缝。\n",
                encoding="utf-8",
            )
            records = load_text_records(str(path), "repair")
            self.assertEqual([record.record_id for record in records], ["PG-01", "PG-02"])
            self.assertEqual(records[0].text, "釉料配方中钠钙作助熔组分。")
            self.assertEqual(records[1].text, "焊边使用铅锡填缝。")


class EndToEndSampleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "archive.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def _workbench(self, annotations=None, auto_confirm=True, min_margin=0.8):
        return Workbench(
            dictionary_path=str(DATA / "abbreviations.json"),
            catalog_path=str(DATA / "glaze_catalog.json"),
            records_path=str(DATA / "repair_records.jsonl"),
            drawings_path=str(DATA / "drawing_notes.jsonl"),
            db_path=self.db,
            annotations_path=str(annotations) if annotations else None,
            min_margin=min_margin,
            auto_confirm=auto_confirm,
        )

    def test_dual_context_selects_different_expansions(self):
        workbench = self._workbench(auto_confirm=False)
        try:
            bundle = workbench.analyze()
            repair_001 = _source(workbench, bundle, "CG-001", "repair")
            first = _candidate(repair_001, "钠钙", 0)
            second = _candidate(repair_001, "钠钙", 1)
            self.assertEqual(first["selected_expansion"], "钠钙助熔组分")
            self.assertEqual(second["selected_expansion"], "钠钙玻璃基体化学成分")
            self.assertGreater(first["score_gap"], 0.8)
            self.assertGreater(second["score_gap"], 0.8)

            repair_002 = _source(workbench, bundle, "CG-002", "repair")
            drawing_002 = _source(workbench, bundle, "CG-002", "drawing")
            solder = _candidate(repair_002, "Pb-Sn")
            came = _candidate(drawing_002, "Pb-Sn")
            self.assertEqual(solder["selected_expansion"], "铅锡焊料")
            self.assertEqual(came["selected_expansion"], "铅锡金属条带")
            self.assertIn("焊边", solder["evidence"]["context_snippet"]["text"])
            self.assertIn("嵌条", came["evidence"]["context_snippet"]["text"])
        finally:
            workbench.close()

    def test_normalization_preserves_all_non_abbreviation_characters(self):
        workbench = self._workbench(auto_confirm=False)
        try:
            bundle = workbench.analyze()
            for record in bundle.records:
                for source in record["sources"]:
                    _assert_replacements_aligned(self, source)
            repair_001 = _source(workbench, bundle, "CG-001", "repair")
            self.assertEqual(
                "釉料配方段：钠钙助熔组分按助熔组分加入，调制时与钴蓝釉料共同球磨。"
                "色片基体段：同一色片的钠钙玻璃基体化学成分玻璃基体出现细微裂纹。",
                repair_001["normalized_text"],
            )
            low = _candidate(_source(workbench, bundle, "CG-004", "repair"), "钠钙")
            self.assertEqual(low["confidence"], "low")
            self.assertIsNone(low["final_expansion"])
            self.assertIsNone(low["replacement"])
            self.assertIn("score_margin_below_threshold", low["low_confidence_reasons"])
        finally:
            workbench.close()

    def test_annotation_check_and_unregistered_candidate(self):
        workbench = self._workbench(annotations=DATA / "annotated_expansions.jsonl")
        try:
            bundle = workbench.analyze()
            check = bundle.annotation_check
            self.assertEqual(check["total_annotations"], 5)
            self.assertEqual(check["consistent_count"], 5)
            self.assertEqual(check["inconsistent_count"], 0)
            self.assertEqual(check["missing_count"], 0)
            source_003 = _source(workbench, bundle, "CG-003", "repair")
            self.assertEqual(
                [item["surface_form"] for item in source_003["unregistered_candidates"]],
                ["KNa"],
            )
            self.assertEqual(source_003["unregistered_candidates"][0]["start"], 7)
            self.assertEqual(source_003["unregistered_candidates"][0]["end"], 10)
        finally:
            workbench.close()

    def test_confirmed_result_is_reused_and_removed_from_queue(self):
        workbench = self._workbench(auto_confirm=True)
        try:
            bundle = workbench.analyze()
            low = _candidate(_source(workbench, bundle, "CG-004", "repair"), "钠钙")
            self.assertEqual(low["confidence"], "low")
            queued = [
                item
                for item in workbench.store.list_low_confidence("CG-004")
                if item["abbreviation_norm"] == "钠钙"
            ]
            self.assertEqual(len(queued), 1)
            item = queued[0]
            workbench.store.save_confirmation(
                item["record_id"],
                item["source"],
                item["abbreviation_norm"],
                item["surface_form"],
                int(item["occurrence_index"]),
                item["context_signature"],
                "钠钙助熔组分",
                "钠钙助熔组分",
                "釉料配方",
                1.0,
                0.8,
                item["evidence_json"],
                origin="manual",
                overwrite=True,
            )
            workbench.store.delete_low_confidence(
                item["record_id"],
                item["source"],
                item["abbreviation_norm"],
                int(item["occurrence_index"]),
            )
        finally:
            workbench.close()

        workbench = self._workbench(auto_confirm=True)
        try:
            bundle = workbench.analyze()
            reused = _candidate(_source(workbench, bundle, "CG-004", "repair"), "钠钙")
            self.assertTrue(reused["confirmed_reused"])
            self.assertEqual(reused["selected_expansion"], "钠钙助熔组分")
            self.assertEqual(reused["final_expansion"], "钠钙助熔组分")
            self.assertEqual(reused["confidence"], "high")
            remaining = [
                item
                for item in workbench.store.list_low_confidence("CG-004")
                if item["abbreviation_norm"] == "钠钙"
            ]
            self.assertEqual(remaining, [])
            self.assertIn(
                "钠钙助熔组分",
                _source(workbench, bundle, "CG-004", "repair")["normalized_text"],
            )
        finally:
            workbench.close()

    def test_confirmed_unregistered_candidate_is_reused(self):
        workbench = self._workbench(auto_confirm=False)
        try:
            bundle = workbench.analyze()
            item = next(
                candidate
                for candidate in _source(workbench, bundle, "CG-003", "repair")[
                    "unregistered_candidates"
                ]
                if candidate["surface_form"] == "KNa"
            )
            self.assertEqual(item["confidence"], "low")
            queued = workbench.store.list_low_confidence("CG-003")
            queue_item = next(
                candidate for candidate in queued if candidate["abbreviation_norm"] == "kna"
            )
            workbench.store.save_confirmation(
                queue_item["record_id"],
                queue_item["source"],
                queue_item["abbreviation_norm"],
                queue_item["surface_form"],
                int(queue_item["occurrence_index"]),
                queue_item["context_signature"],
                "钾钠助熔组分",
                "钾钠助熔组分",
                "釉料配方",
                1.0,
                1.0,
                queue_item["evidence_json"],
                origin="manual",
                overwrite=True,
            )
            workbench.store.delete_low_confidence(
                queue_item["record_id"],
                queue_item["source"],
                queue_item["abbreviation_norm"],
                int(queue_item["occurrence_index"]),
            )
        finally:
            workbench.close()

        workbench = self._workbench(auto_confirm=False)
        try:
            bundle = workbench.analyze()
            item = next(
                candidate
                for candidate in _source(workbench, bundle, "CG-003", "repair")[
                    "unregistered_candidates"
                ]
                if candidate["surface_form"] == "KNa"
            )
            self.assertTrue(item["confirmed_reused"])
            self.assertEqual(item["final_expansion"], "钾钠助熔组分")
            self.assertEqual(item["replacement"]["original_surface"], "KNa")
            self.assertIn(
                "钾钠助熔组分",
                _source(workbench, bundle, "CG-003", "repair")["normalized_text"],
            )
            self.assertEqual(workbench.store.list_low_confidence("CG-003"), [])
        finally:
            workbench.close()

    def test_annotation_mismatch_reports_abbreviation_context_and_scores(self):
        annotation_path = Path(self.tmp.name) / "wrong_annotation.jsonl"
        annotation_path.write_text(
            json.dumps(
                {
                    "annotation_id": "BAD-001",
                    "record_id": "CG-002",
                    "source": "repair",
                    "abbreviation": "Pb-Sn",
                    "occurrence_index": 0,
                    "correct_expansion": "铅锡金属条带",
                    "context": "先以Pb-Sn填缝",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        workbench = self._workbench(annotations=annotation_path, auto_confirm=False)
        try:
            bundle = workbench.analyze()
            check = bundle.annotation_check
            self.assertEqual(check["consistent_count"], 0)
            self.assertEqual(check["inconsistent_count"], 1)
            mismatch = check["mismatches"][0]
            self.assertEqual(mismatch["abbreviation"], "Pb-Sn")
            self.assertIn("填缝", mismatch["context"])
            self.assertEqual(mismatch["selected_expansion"], "铅锡焊料")
            self.assertIsNotNone(mismatch["score"])
            self.assertIsNotNone(mismatch["score_gap"])
        finally:
            workbench.close()


class ConflictTests(unittest.TestCase):
    def test_dictionary_prior_that_conflicts_with_context_stays_low_confidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            dictionary = tmp / "dictionary.json"
            records = tmp / "records.jsonl"
            catalog = tmp / "catalog.json"
            db = tmp / "archive.sqlite3"
            dictionary.write_text(
                json.dumps(
                    {
                        "entries": [
                            {
                                "entry_id": "CONFLICT-01",
                                "abbreviation": "甲乙",
                                "senses": [
                                    {
                                        "expansion": "釉料配方组分",
                                        "domain": "釉料配方",
                                        "context_terms": ["釉料", "配方"],
                                        "prior": 8.0,
                                    },
                                    {
                                        "expansion": "焊边粘接焊料",
                                        "domain": "焊边粘接",
                                        "context_terms": ["焊边", "粘接"],
                                        "prior": 1.0,
                                    },
                                ],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            records.write_text(
                '{"record_id":"X-001","text":"焊边粘接处使用甲乙，并沿焊缝压实。"}\n',
                encoding="utf-8",
            )
            catalog.write_text('{"entries":[]}', encoding="utf-8")

            workbench = Workbench(
                str(dictionary),
                str(catalog),
                str(records),
                "",
                str(db),
                min_margin=0.2,
                auto_confirm=False,
            )
            try:
                bundle = workbench.analyze()
                source = bundle.records[0]["sources"][0]
                candidate = source["candidates"][0]
                self.assertEqual(candidate["confidence"], "low")
                self.assertIn(
                    "context_dictionary_conflict",
                    candidate["low_confidence_reasons"],
                )
                self.assertIsNone(candidate["final_expansion"])
                self.assertIsNone(candidate["replacement"])
                self.assertGreater(candidate["score_gap"], 0.2)
                self.assertIn(
                    "焊边",
                    candidate["evidence"]["context_snippet"]["text"],
                )
            finally:
                workbench.close()


class CliTests(unittest.TestCase):
    def _run(self, *args, cwd=ROOT):
        return subprocess.run(
            [sys.executable, str(ROOT / "archive_workbench.py"), *args],
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_cli_analyze_confirm_and_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = tmp / "archive.sqlite3"
            report1 = tmp / "report1.json"
            report2 = tmp / "report2.json"
            queue_path = tmp / "queue.json"
            analysis_args = [
                "analyze",
                "--records",
                str(DATA / "repair_records.jsonl"),
                "--drawings",
                str(DATA / "drawing_notes.jsonl"),
                "--dictionary",
                str(DATA / "abbreviations.json"),
                "--catalog",
                str(DATA / "glaze_catalog.json"),
                "--annotations",
                str(DATA / "annotated_expansions.jsonl"),
                "--db",
                str(db),
            ]
            result = self._run(*analysis_args, "--output", str(report1))
            self.assertEqual(result.returncode, 0, result.stderr)
            first = json.loads(report1.read_text(encoding="utf-8"))
            self.assertEqual(first["annotation_check"]["consistent_count"], 5)
            self.assertEqual(first["summary"]["low_confidence_count"], 1)

            result = self._run(
                "queue", "--db", str(db), "--record-id", "CG-004", "--output", str(queue_path)
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            queue = json.loads(queue_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(queue["count"], 1)

            result = self._run(
                "confirm",
                "--db",
                str(db),
                "--record-id",
                "CG-004",
                "--abbreviation",
                "钠钙",
                "--expansion",
                "钠钙助熔组分",
                "--all-occurrences",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            confirmed = json.loads(result.stdout)
            self.assertGreaterEqual(len(confirmed["confirmed"]), 1)

            result = self._run(*analysis_args, "--output", str(report2))
            self.assertEqual(result.returncode, 0, result.stderr)
            second = json.loads(report2.read_text(encoding="utf-8"))
            self.assertGreater(second["summary"]["confirmed_reused_count"], 0)
            self.assertEqual(
                second["summary"]["confirmed_reused_count"],
                first["summary"]["high_confidence_count"] + 1,
            )
            repair_004 = [
                source
                for record in second["records"]
                if record["record_id"] == "CG-004"
                for source in record["sources"]
                if source["source"] == "repair"
            ][0]
            reused = [
                candidate
                for candidate in repair_004["candidates"]
                if candidate["surface_form"] == "钠钙"
            ][0]
            self.assertTrue(reused["confirmed_reused"])
            self.assertEqual(reused["final_expansion"], "钠钙助熔组分")
            self.assertNotIn(
                "CG-004",
                {
                    item["record_id"] for item in second["low_confidence"]
                },
            )


if __name__ == "__main__":
    unittest.main()
