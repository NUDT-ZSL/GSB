from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from ferry_prosody.context import load_context
from ferry_prosody.dictionary import PhonemeDictionary
from ferry_prosody.errors import ErrorCode
from ferry_prosody.models import DocumentPrediction
from ferry_prosody.output import write_outputs
from ferry_prosody.pipeline import compare_predictions, predict_document


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_TEXT = (ROOT / "data" / "ferry_broadcast.txt").read_text(encoding="utf-8")


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dictionary = PhonemeDictionary.load(
            ROOT / "data" / "syllable_phonemes.json"
        ).dictionary

    def context(self, **changes):
        context = load_context(ROOT / "data" / "context.json")
        for key, value in changes.items():
            setattr(context, key, value)
        return context

    def predict(self, text: str = SAMPLE_TEXT, **context_changes):
        return predict_document(
            text,
            self.dictionary,
            self.context(**context_changes),
        )

    def test_lexical_units_and_time_expansion(self) -> None:
        prediction = self.predict("17:30由三号泊位登船的轮渡MF8307航班抵达。")
        tokens = [
            token for sentence in prediction.sentences for token in sentence.tokens
        ]
        by_text = {token.text: token for token in tokens}
        self.assertIn("17:30", by_text)
        self.assertEqual(by_text["17:30"].pos, "TIME")
        self.assertEqual(by_text["17:30"].spoken, "十七点三十分")
        self.assertIn("MF8307", by_text)
        self.assertEqual(by_text["MF8307"].pos, "FLIGHT")
        self.assertIn("轮渡", by_text)
        self.assertEqual(by_text["轮渡"].pos, "N")
        time_syllables = [item.text for item in by_text["17:30"].syllables]
        self.assertEqual("".join(time_syllables), "十七点三十分")
        self.assertTrue(any(syllable.stress for syllable in prediction.syllables))

    def test_phrase_types_nesting_and_partition(self) -> None:
        prediction = self.predict()
        types = {phrase.phrase_type for phrase in prediction.phrases}
        self.assertEqual(types, {"陈述", "警示", "时间列举", "登船指示"})
        nested = [
            phrase
            for phrase in prediction.phrases
            if phrase.parent_id is not None
        ]
        self.assertTrue(nested)
        for sentence in prediction.sentences:
            leaves = sorted(
                (
                    phrase
                    for phrase in sentence.phrases
                    if phrase.is_leaf
                ),
                key=lambda item: item.start_syllable,
            )
            expected_start = sentence.start_syllable
            for leaf in leaves:
                self.assertEqual(leaf.start_syllable, expected_start)
                self.assertGreaterEqual(leaf.end_syllable, leaf.start_syllable)
                expected_start = leaf.end_syllable + 1
            self.assertEqual(expected_start - 1, sentence.end_syllable)
        sentence_two = prediction.sentences[1]
        self.assertTrue(
            any(
                phrase.parent_id == "S002-P01"
                and phrase.phrase_type == "警示"
                for phrase in sentence_two.phrases
            )
        )
        insertion = self.predict("受潮位上涨影响（请留意广播）暂停靠泊。")
        insertion_children = [
            phrase
            for phrase in insertion.phrases
            if phrase.parent_id is not None
        ]
        self.assertTrue(
            any("请留意广播" in phrase.text for phrase in insertion_children)
        )
        self.assertTrue(
            any("暂停靠泊" in phrase.text for phrase in insertion_children)
        )

    def test_annotation_timeline_and_phrase_closure(self) -> None:
        prediction = self.predict()
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_outputs(prediction, temporary)
            with paths.annotations.open(encoding="utf-8") as handle:
                annotations = list(csv.DictReader(handle, delimiter="\t"))
            with paths.phonemes.open(encoding="utf-8") as handle:
                phonemes = list(csv.DictReader(handle, delimiter="\t"))
            with paths.syllables.open(encoding="utf-8") as handle:
                syllable_rows = list(csv.DictReader(handle, delimiter="\t"))
            with paths.prosody.open(encoding="utf-8") as handle:
                prosody = list(csv.DictReader(handle, delimiter="\t"))

            self.assertEqual(
                list(annotations[0]),
                [
                    "syllable_index",
                    "phonemes",
                    "start_ms",
                    "duration_ms",
                    "phrase_id",
                    "stress",
                ],
            )
            self.assertEqual(
                list(phonemes[0]),
                [
                    "phoneme_index",
                    "syllable_index",
                    "phoneme",
                    "start_ms",
                    "duration_ms",
                    "phrase_id",
                    "stress",
                ],
            )
            self.assertEqual(len(syllable_rows), len(annotations))
            for row in syllable_rows:
                duration = int(row["duration_ms"])
                self.assertLessEqual(int(row["ci_low_ms"]), duration)
                self.assertGreaterEqual(int(row["ci_high_ms"]), duration)
                self.assertIn(row["stress"], {"0", "1"})
                self.assertIn(row["low_confidence"], {"0", "1"})
            cursor = 0
            annotation_by_syllable = {}
            for row in annotations:
                start = int(row["start_ms"])
                duration = int(row["duration_ms"])
                self.assertEqual(start, cursor)
                self.assertGreater(duration, 0)
                self.assertTrue(row["phonemes"])
                cursor += duration
                annotation_by_syllable[int(row["syllable_index"])] = int(
                    row["duration_ms"]
                )
            phoneme_cursor = 0
            phoneme_sum_by_syllable = defaultdict(int)
            for row in phonemes:
                start = int(row["start_ms"])
                duration = int(row["duration_ms"])
                self.assertEqual(start, phoneme_cursor)
                self.assertGreaterEqual(duration, 0)
                phoneme_cursor += duration
                phoneme_sum_by_syllable[int(row["syllable_index"])] += duration
            self.assertEqual(phoneme_cursor, cursor)
            for syllable_index, duration in annotation_by_syllable.items():
                self.assertEqual(
                    phoneme_sum_by_syllable[syllable_index], duration
                )

            for row in prosody:
                if row["is_leaf"] != "1":
                    continue
                actual = sum(
                    annotation_by_syllable[index]
                    for index in range(
                        int(row["start_syllable"]),
                        int(row["end_syllable"]) + 1,
                    )
                )
                self.assertEqual(actual, int(row["target_after_ms"]))

            probe = prediction.sentences[0]
            self.assertGreaterEqual(
                probe.window.after_total_ms, probe.window.min_ms
            )
            self.assertLessEqual(
                probe.window.after_total_ms, probe.window.max_ms
            )

    def test_window_compression_and_priority_stretch(self) -> None:
        prediction = self.predict()
        triggers = {
            sentence.sentence_id: sentence.window.trigger
            for sentence in prediction.sentences
        }
        self.assertIn("compressed", triggers.values())
        self.assertIn("stretched", triggers.values())
        for sentence in prediction.sentences:
            self.assertGreaterEqual(
                sentence.window.after_total_ms, sentence.window.min_ms
            )
            self.assertLessEqual(
                sentence.window.after_total_ms, sentence.window.max_ms
            )
        stretched = next(
            sentence
            for sentence in prediction.sentences
            if sentence.window.trigger == "stretched"
        )
        before = {
            phrase.phrase_id: phrase.target_before_ms
            for phrase in stretched.phrases
            if phrase.is_leaf
        }
        after = {
            phrase.phrase_id: phrase.target_after_ms
            for phrase in stretched.phrases
            if phrase.is_leaf
        }
        growth = {
            phrase.phrase_type: after[phrase.phrase_id]
            - before[phrase.phrase_id]
            for phrase in stretched.phrases
            if phrase.is_leaf
        }
        self.assertGreater(growth.get("时间列举", 0), 0)

    def test_context_difference_is_confined_to_warning_and_time(self) -> None:
        delayed = self.predict(
            delayed=True,
            sentence_windows={},
            window_min_ms=1,
            window_max_ms=99999,
        )
        normal = self.predict(
            delayed=False,
            sentence_windows={},
            window_min_ms=1,
            window_max_ms=99999,
        )
        delayed_syllables = {item.index: item for item in delayed.syllables}
        normal_syllables = {item.index: item for item in normal.syllables}
        differences = [
            (
                delayed_syllables[index].phrase_type,
                delayed_syllables[index].duration_ms
                - normal_syllables[index].duration_ms,
            )
            for index in delayed_syllables
            if delayed_syllables[index].duration_ms
            != normal_syllables[index].duration_ms
        ]
        self.assertTrue(differences)
        self.assertTrue(all(delta > 0 for _, delta in differences))
        self.assertTrue(
            all(
                phrase_type in {"警示", "时间列举"}
                for phrase_type, _ in differences
            )
        )
        self.assertGreater(
            sum(item.duration_ms for item in delayed.syllables),
            sum(item.duration_ms for item in normal.syllables),
        )

    def test_unknown_character_has_low_confidence_fallback(self) -> None:
        prediction = self.predict("潮位上涨龘。")
        unknown = [item for item in prediction.syllables if item.text == "龘"]
        self.assertEqual(len(unknown), 1)
        self.assertTrue(unknown[0].low_confidence)
        self.assertTrue(unknown[0].phonemes)
        self.assertTrue(
            any(
                item.code == ErrorCode.DICT_PHONEME_MISSING
                and "龘" in item.message
                for item in prediction.diagnostics
            )
        )

    def test_empty_text_and_unreachable_window_have_distinct_codes(self) -> None:
        empty = predict_document(
            "",
            self.dictionary,
            self.context(),
        )
        self.assertFalse(empty.sentences)
        self.assertTrue(
            any(
                item.code == ErrorCode.EMPTY_TEXT
                for item in empty.diagnostics
            )
        )
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_outputs(empty, temporary)
            self.assertEqual(
                paths.annotations.read_text(encoding="utf-8").strip(),
                "syllable_index\tphonemes\tstart_ms\tduration_ms\tphrase_id\tstress",
            )

        too_short = predict_document(
            "潮位上涨。",
            self.dictionary,
            self.context(
                sentence_windows={},
                window_min_ms=1,
                window_max_ms=3,
            ),
        )
        self.assertTrue(
            any(
                item.code == ErrorCode.WINDOW_UNREACHABLE
                for item in too_short.diagnostics
            )
        )
        self.assertTrue(all(item.duration_ms >= 1 for item in too_short.syllables))

        invalid = predict_document(
            "潮位。",
            self.dictionary,
            self.context(
                sentence_windows={},
                window_min_ms=20,
                window_max_ms=10,
            ),
        )
        self.assertTrue(
            any(
                item.code == ErrorCode.INVALID_WINDOW
                for item in invalid.diagnostics
            )
        )

    def test_incremental_matches_full_for_modification_and_append(self) -> None:
        baseline = self.predict()
        baseline_roundtrip = DocumentPrediction.from_dict(
            json.loads(json.dumps(baseline.to_dict(), ensure_ascii=False))
        )

        revised_text = SAMPLE_TEXT.replace(
            "预计18:10改由二号泊位登船",
            "预计18:25改由二号泊位登船",
        )
        incremental = predict_document(
            revised_text,
            self.dictionary,
            self.context(),
            previous=baseline_roundtrip,
            verify_full=True,
        )
        full = predict_document(
            revised_text,
            self.dictionary,
            self.context(),
        )
        equivalent, differences = compare_predictions(incremental, full)
        self.assertTrue(equivalent, differences[:3])
        self.assertEqual(
            incremental.incremental_report["recomputed_sentences"], ["S003"]
        )
        self.assertEqual(
            set(incremental.incremental_report["reused_sentences"]),
            {"S001", "S002", "S004"},
        )
        self.assertIn("B002:S002", incremental.incremental_report[
            "recomputed_pause_nodes"
        ])
        self.assertIn("B003:S003", incremental.incremental_report[
            "recomputed_pause_nodes"
        ])
        self.assertTrue(incremental.incremental_report["full_equivalence"])

        appended_text = revised_text + "\n请留意潮位变化。"
        appended = predict_document(
            appended_text,
            self.dictionary,
            self.context(),
            previous=incremental,
            verify_full=True,
        )
        appended_full = predict_document(
            appended_text,
            self.dictionary,
            self.context(),
        )
        equivalent, differences = compare_predictions(appended, appended_full)
        self.assertTrue(equivalent, differences[:3])
        self.assertEqual(
            appended.incremental_report["recomputed_sentences"], ["S005"]
        )
        self.assertEqual(
            set(appended.incremental_report["reused_sentences"]),
            {"S001", "S002", "S003", "S004"},
        )

    def test_cli_generates_outputs_and_incremental_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            full_dir = root / "full"
            command = [
                sys.executable,
                "-m",
                "ferry_prosody",
                "predict",
                "--text",
                str(ROOT / "data" / "ferry_broadcast.txt"),
                "--dict",
                str(ROOT / "data" / "syllable_phonemes.json"),
                "--context",
                str(ROOT / "data" / "context.json"),
                "--out",
                str(full_dir),
            ]
            completed = subprocess.run(
                command,
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            for name in (
                "annotations.tsv",
                "phonemes.tsv",
                "syllables.tsv",
                "prosody.tsv",
                "diagnostics.json",
                "window_report.json",
                "prediction_cache.json",
                "incremental_report.json",
            ):
                self.assertTrue((full_dir / name).is_file(), name)

            revised = root / "revised.txt"
            revised.write_text(
                SAMPLE_TEXT.replace("预计18:10", "预计18:35"),
                encoding="utf-8",
            )
            incremental_dir = root / "incremental"
            incremental_command = [
                sys.executable,
                "-m",
                "ferry_prosody",
                "incremental",
                "--text",
                str(revised),
                "--dict",
                str(ROOT / "data" / "syllable_phonemes.json"),
                "--context",
                str(ROOT / "data" / "context.json"),
                "--previous-cache",
                str(full_dir / "prediction_cache.json"),
                "--out",
                str(incremental_dir),
            ]
            completed = subprocess.run(
                incremental_command,
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            report = json.loads(
                (incremental_dir / "incremental_report.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(report["recomputed_sentences"], ["S003"])
            self.assertTrue(report["full_equivalence"])


if __name__ == "__main__":
    unittest.main()
