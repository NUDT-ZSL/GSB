import contextlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mortise_tenon.cli import main as cli_main
from mortise_tenon.dependency import validate_dependency
from mortise_tenon.pipeline import run_process


DATA_DIR = ROOT / "data"
RECORD_DIR = DATA_DIR / "records"
LAUNCHER = ROOT / "mortise_archive.py"


class PipelineFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temp_dir.name)
        self.output_dir = self.tmp / "output"
        self.db_path = self.tmp / "mortise_archive.db"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_pipeline(self, gap_threshold: float = 1.0):
        return run_process(
            record_dir=RECORD_DIR,
            data_dir=DATA_DIR,
            output_dir=self.output_dir,
            db_path=self.db_path,
            gap_threshold=gap_threshold,
        )

    def load_output(self, name: str):
        return json.loads((self.output_dir / name).read_text(encoding="utf-8"))

    def find_candidate(self, candidates_doc: dict, record_id: str, sentence_index: int, ordinal: int):
        record = next(item for item in candidates_doc["records"] if item["record_id"] == record_id)
        return next(
            candidate
            for candidate in record["candidates"]
            if candidate["sentence_index"] == sentence_index
            and candidate["candidate_ordinal_in_sentence"] == ordinal
        )

    def test_offsets_are_character_aligned(self) -> None:
        self.run_pipeline()
        segmentation = self.load_output("segmentation.json")
        checked_tokens = 0
        for record in segmentation["records"]:
            for sentence in record["sentences"]:
                for token in sentence["tokens"]:
                    checked_tokens += 1
                    self.assertEqual(
                        sentence["text"][token["start"] : token["end"]],
                        token["text"],
                        (record["record_id"], sentence["sentence_index"], token),
                    )
                    self.assertGreaterEqual(token["start"], 0)
                    self.assertLessEqual(token["end"], len(sentence["text"]))
        self.assertGreater(checked_tokens, 300)

    def test_dependency_forest_has_one_reachable_root_per_sentence(self) -> None:
        result = self.run_pipeline()
        self.assertEqual(result["dependency_errors"], [])
        dependencies = self.load_output("dependencies.json")
        sentence_count = 0
        for record in dependencies["records"]:
            for analysis in record["analyses"]:
                sentence_count += 1
                self.assertEqual(validate_dependency(analysis), [])
                root_arcs = [arc for arc in analysis["arcs"] if arc["relation"] == "root"]
                self.assertEqual(len(root_arcs), 1)
                self.assertEqual(root_arcs[0]["head"], None)
                self.assertEqual(root_arcs[0]["dependent"], analysis["root_token_id"])
        self.assertGreater(sentence_count, 40)

    def test_cross_process_sense_differentiation_and_quality(self) -> None:
        result = self.run_pipeline()
        evaluation = result["evaluation"]
        self.assertEqual(evaluation["sample_total"], 21)
        self.assertEqual(evaluation["rule_based"]["decided_samples"], 17)
        self.assertEqual(evaluation["rule_based"]["correct_samples"], 17)
        self.assertEqual(evaluation["rule_based"]["wrong_samples"], 0)
        self.assertEqual(evaluation["rule_based"]["selection_accuracy"], 1.0)
        correction = evaluation["low_confidence_annotation_correction"]
        self.assertEqual(correction["annotated_low_confidence_items"], 4)
        self.assertEqual(correction["corrected_by_annotations"], 4)
        self.assertEqual(correction["correction_rate"], 1.0)

        candidates = self.load_output("candidates.json")
        pao_prep = self.find_candidate(candidates, "ZM-2026-001", 8, 0)
        pao_shape = self.find_candidate(candidates, "ZM-2026-002", 8, 0)
        cuo_prep = self.find_candidate(candidates, "ZM-2026-001", 9, 0)
        cuo_shape = self.find_candidate(candidates, "ZM-2026-002", 9, 0)

        self.assertEqual(pao_prep["process_name"], "备料")
        self.assertEqual(pao_prep["auto_selected_sense_id"], "pao-prep-flat")
        self.assertEqual(pao_shape["process_name"], "成型")
        self.assertEqual(pao_shape["auto_selected_sense_id"], "pao-shaping-shoulder")
        self.assertNotEqual(pao_prep["auto_selected_sense_id"], pao_shape["auto_selected_sense_id"])

        self.assertEqual(cuo_prep["auto_selected_sense_id"], "cuo-prep-end")
        self.assertEqual(cuo_shape["auto_selected_sense_id"], "cuo-shaping-fit")
        self.assertNotEqual(cuo_prep["auto_selected_sense_id"], cuo_shape["auto_selected_sense_id"])

        unresolved = self.find_candidate(candidates, "ZM-2026-005", 6, 0)
        self.assertTrue(unresolved["process_unresolved"])
        self.assertTrue(unresolved["auto_low_confidence"])
        self.assertIsNone(unresolved["auto_selected_sense_id"])

        archive = self.load_output("archive.json")
        cross_pao = [
            step
            for step in archive["steps"]
            if step["term"] == "刨"
            and step["record_id"] in {"ZM-2026-001", "ZM-2026-002"}
            and step["matched_text"] == "刨"
        ]
        self.assertEqual(
            sorted((step["record_id"], step["sense_id"]) for step in cross_pao),
            [
                ("ZM-2026-001", "pao-prep-flat"),
                ("ZM-2026-002", "pao-shaping-shoulder"),
            ],
        )
        for step in archive["steps"]:
            self.assertIn("original_sentence", step)
            self.assertIn("backfilled_sentence", step)
            self.assertIn(step["sense_id"], step["backfilled_sentence"])

    def test_gap_threshold_marks_close_candidate_low(self) -> None:
        result = self.run_pipeline(gap_threshold=2.5)
        self.assertEqual(result["review_count"], 5)
        close_candidate = next(
            review
            for review in result["open_reviews"]
            if review["record_id"] == "ZM-2026-005" and review["sentence_index"] == 7 and review["term"] == "刨"
        )
        self.assertLess(close_candidate["score_gap"], 2.5)

    def test_search_command_filters_archive(self) -> None:
        self.run_pipeline()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = cli_main(
                [
                    "search",
                    "--db",
                    str(self.db_path),
                    "--term",
                    "刨",
                    "--process",
                    "备料",
                    "--json",
                ]
            )
        self.assertEqual(exit_code, 0)
        payload = json.loads(output.getvalue())
        self.assertGreaterEqual(payload["count"], 2)
        self.assertTrue(
            all(step["term"] == "刨" and step["process_name"] == "备料" for step in payload["steps"])
        )
        shape_output = io.StringIO()
        with contextlib.redirect_stdout(shape_output):
            cli_main(
                [
                    "search",
                    "--db",
                    str(self.db_path),
                    "--term",
                    "刨",
                    "--process",
                    "成型",
                    "--sense",
                    "pao-shaping-shoulder",
                    "--json",
                ]
            )
        shape_payload = json.loads(shape_output.getvalue())
        self.assertEqual(shape_payload["count"], 3)
        self.assertEqual(
            {step["record_id"] for step in shape_payload["steps"]},
            {"ZM-2026-002", "ZM-2026-004", "ZM-2026-005"},
        )
        main_shape = next(step for step in shape_payload["steps"] if step["record_id"] == "ZM-2026-002")
        self.assertEqual(main_shape["matched_text"], "刨")

    def test_teacher_confirmation_persists_and_archive_stays_stable(self) -> None:
        first = self.run_pipeline()
        review = next(
            item
            for item in first["open_reviews"]
            if item["record_id"] == "ZM-2026-005"
            and item["sentence_index"] == 6
            and item["term"] == "刨"
        )

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = cli_main(
                [
                    "confirm",
                    review["review_uid"],
                    "--sense",
                    "pao-prep-flat",
                    "--db",
                    str(self.db_path),
                    "--by",
                    "test-teacher",
                    "--note",
                    "自动化验收确认",
                ]
            )
        self.assertEqual(exit_code, 0)
        self.assertIn("已确认 刨 -> pao-prep-flat", output.getvalue())

        bad_output = io.StringIO()
        with contextlib.redirect_stderr(bad_output):
            bad_exit = cli_main(
                [
                    "confirm",
                    review["review_uid"],
                    "--sense",
                    "not-a-sense",
                    "--db",
                    str(self.db_path),
                ]
            )
        self.assertEqual(bad_exit, 2)

        second = self.run_pipeline()
        self.assertEqual(second["open_review_count"], 3)
        self.assertEqual(second["archive_step_count"], 23)

        candidates = self.load_output("candidates.json")
        confirmed = self.find_candidate(candidates, "ZM-2026-005", 6, 0)
        self.assertEqual(confirmed["selected_sense_id"], "pao-prep-flat")
        self.assertEqual(confirmed["decision_source"], "teacher_confirmed")
        self.assertFalse(confirmed["low_confidence"])

        archive_after_confirm = self.load_output("archive.json")
        confirmed_step = next(
            step for step in archive_after_confirm["steps"] if step["occurrence_uid"] == review["occurrence_uid"]
        )
        self.assertEqual(confirmed_step["sense_id"], "pao-prep-flat")
        self.assertEqual(confirmed_step["decision_source"], "teacher_confirmed")

        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            log_count = connection.execute("SELECT COUNT(*) FROM confirmation_log").fetchone()[0]
            current = connection.execute("SELECT * FROM confirmed_occurrences").fetchone()
            review_row = connection.execute(
                "SELECT status, confirmed_sense_id FROM review_items WHERE review_uid=?",
                (review["review_uid"],),
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(log_count, 1)
        self.assertIsNotNone(current)
        self.assertEqual(current["sense_id"], "pao-prep-flat")
        self.assertEqual(review_row["status"], "confirmed")
        self.assertEqual(review_row["confirmed_sense_id"], "pao-prep-flat")

        stable_before = {
            step["step_id"]: (step["sense_id"], step["sequence"], step["process_name"])
            for step in archive_after_confirm["steps"]
        }
        third = self.run_pipeline()
        self.assertEqual(third["open_review_count"], 3)
        archive_after_rerun = self.load_output("archive.json")
        stable_after = {
            step["step_id"]: (step["sense_id"], step["sequence"], step["process_name"])
            for step in archive_after_rerun["steps"]
        }
        for step_id, value in stable_before.items():
            self.assertEqual(stable_after[step_id], value)

        cli_review_output = io.StringIO()
        with contextlib.redirect_stdout(cli_review_output):
            cli_main(["reviews", "--db", str(self.db_path), "--status", "confirmed"])
        self.assertIn(review["review_uid"], cli_review_output.getvalue())

        subprocess_result = subprocess.run(
            [sys.executable, str(LAUNCHER), "stats", "--db", str(self.db_path), "--output-dir", str(self.output_dir)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(subprocess_result.returncode, 0, subprocess_result.stderr)
        self.assertIn("SQLite 统计", subprocess_result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
