from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from h3_resume.errors import LoadError
from h3_resume.generator import generate_bundle as generate_bundle_payload
from h3_resume.loader import load_bundle
from h3_resume.pipeline import analyze_bundle, persist_analysis
from h3_resume.reference import check_embedded_truth, compare_analysis
from h3_resume.store import StateStore
from h3_resume.util import canonical_json, read_json, write_json
from h3_resume.verifier import verify_manual_root, verify_output_dir


def generate_bundle(path: Path, seed: int = 20261207, shuffle_events: bool = False) -> Path:
    result = generate_bundle_payload(path, seed=seed, shuffle_events=shuffle_events)
    return Path(result["output_dir"])


class DeterminismTests(unittest.TestCase):
    def test_same_seed_produces_byte_identical_dataset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            first = base / "first"
            second = base / "second"
            generate_bundle(first, seed=7301)
            generate_bundle(second, seed=7301)
            first_files = {
                path.relative_to(first): path.read_bytes()
                for path in first.rglob("*")
                if path.is_file()
            }
            second_files = {
                path.relative_to(second): path.read_bytes()
                for path in second.rglob("*")
                if path.is_file()
            }
            self.assertEqual(set(first_files), set(second_files))
            for relative_path, payload in first_files.items():
                self.assertEqual(payload, second_files[relative_path], f"字节不一致: {relative_path}")

    def test_event_order_does_not_change_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            ordered_dir = generate_bundle(base / "ordered", seed=9102)
            shuffled_dir = generate_bundle(base / "shuffled", seed=9102, shuffle_events=True)
            ordered_events = (ordered_dir / "events.jsonl").read_bytes()
            shuffled_events = (shuffled_dir / "events.jsonl").read_bytes()
            self.assertNotEqual(ordered_events, shuffled_events)

            ordered_bundle = load_bundle(ordered_dir)
            shuffled_bundle = load_bundle(shuffled_dir)
            self.assertEqual(ordered_bundle.fingerprint, shuffled_bundle.fingerprint)

            ordered_analysis = analyze_bundle(ordered_bundle)
            shuffled_analysis = analyze_bundle(shuffled_bundle)
            for report_key in ("trajectory", "decisions", "accounts"):
                self.assertEqual(
                    canonical_json(ordered_analysis[report_key]),
                    canonical_json(shuffled_analysis[report_key]),
                    f"{report_key} 受事件顺序影响",
                )
            self.assertTrue(compare_analysis(ordered_bundle, ordered_analysis)["ok"])
            self.assertTrue(compare_analysis(shuffled_bundle, shuffled_analysis)["ok"])


class LoaderValidationTests(unittest.TestCase):
    def test_generated_dataset_loads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            dataset = generate_bundle(Path(temporary) / "data", seed=20261207)
            bundle = load_bundle(dataset)
            self.assertEqual(len(bundle.connections), 6)
            self.assertEqual(len(bundle.streams), 17)

    def test_duplicate_stream_unknown_connection_and_shard_bounds(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "invalid_bundle"
        with self.assertRaises(LoadError) as context:
            load_bundle(fixture)
        codes = {issue.code for issue in context.exception.issues}
        self.assertIn("duplicate_stream_id", codes)
        self.assertIn("event_connection_not_declared", codes)
        self.assertIn("shard_out_of_bounds", codes)

        duplicate = next(issue for issue in context.exception.issues if issue.code == "duplicate_stream_id")
        self.assertEqual(duplicate.conn_id, "conn-bad")
        self.assertEqual(duplicate.stream_id, "str-dup")
        self.assertIn(".stream_id", duplicate.field_path)

        unknown_event = next(issue for issue in context.exception.issues if issue.code == "event_connection_not_declared")
        self.assertEqual(unknown_event.conn_id, "conn-missing")
        self.assertIn(".connection_id", unknown_event.field_path)

        out_of_bounds = next(issue for issue in context.exception.issues if issue.code == "shard_out_of_bounds")
        self.assertEqual(out_of_bounds.conn_id, "conn-bad")
        self.assertEqual(out_of_bounds.stream_id, "str-dup")
        self.assertEqual(out_of_bounds.artifact_id, "art-x")
        self.assertIn(".shard_index", out_of_bounds.field_path)

    def test_mutated_duplicate_and_unknown_event_reports_owner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = generate_bundle(Path(temporary) / "source", seed=20261207)
            bad = Path(temporary) / "bad"
            shutil.copytree(source, bad)

            streams_document = read_json(bad / "streams.json")
            streams_document["streams"].append(dict(streams_document["streams"][0]))
            write_json(bad / "streams.json", streams_document)
            with self.assertRaises(LoadError) as duplicate_context:
                load_bundle(bad)
            self.assertTrue(any(issue.code == "duplicate_stream_id" for issue in duplicate_context.exception.issues))

            unknown_copy = Path(temporary) / "unknown"
            shutil.copytree(source, unknown_copy)
            with (unknown_copy / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "event_id": "evt-unknown-connection",
                            "type": "address_change",
                            "logical_time_ms": 9999,
                            "connection_id": "conn-not-declared",
                            "sequence": 99,
                            "change_id": "chg-unknown",
                            "cause": "nic_switch",
                            "new_path": {
                                "local_address": "192.0.2.1:1",
                                "remote_address": "203.0.113.1:443",
                            },
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            with self.assertRaises(LoadError) as unknown_context:
                load_bundle(unknown_copy)
            issue = next(
                issue
                for issue in unknown_context.exception.issues
                if issue.code == "event_connection_not_declared"
            )
            self.assertEqual(issue.conn_id, "conn-not-declared")

            bounds_copy = Path(temporary) / "bounds"
            shutil.copytree(source, bounds_copy)
            streams_document = read_json(bounds_copy / "streams.json")
            streams_document["streams"][0]["shard_index"] = 999
            write_json(bounds_copy / "streams.json", streams_document)
            with self.assertRaises(LoadError) as bounds_context:
                load_bundle(bounds_copy)
            self.assertTrue(any(issue.code == "shard_out_of_bounds" for issue in bounds_context.exception.issues))


class AcceptanceScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.data_dir = generate_bundle(Path(cls.temporary.name) / "dataset", seed=20261207)
        cls.bundle = load_bundle(cls.data_dir)
        cls.analysis = analyze_bundle(cls.bundle)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_reference_and_embedded_truth_match(self) -> None:
        reference_report = compare_analysis(self.bundle, self.analysis)
        self.assertTrue(reference_report["ok"], json.dumps(reference_report["mismatches"], ensure_ascii=False, indent=2))
        self.assertEqual(reference_report["checked_connections"], 6)
        self.assertEqual(reference_report["checked_migrations"], 6)
        self.assertEqual(reference_report["checked_streams"], 17)

        truth_report = check_embedded_truth(self.bundle, self.analysis)
        self.assertTrue(truth_report["ok"], truth_report["mismatches"])
        self.assertEqual(truth_report["checked_truth_streams"], 17)

    def test_artifact_accounts(self) -> None:
        totals = self.analysis["accounts"]["totals"]
        self.assertEqual(totals["resumable_shard_count"], 5)
        self.assertEqual(totals["completed_shard_count"], 6)
        self.assertEqual(totals["pending_shard_count"], 0)
        self.assertEqual(totals["restart_task_count"], 6)
        self.assertEqual(totals["confirmed_bytes_total"], 164816)
        self.assertEqual(totals["validation_timeout_interruptions"], 2)
        self.assertEqual(totals["validation_failed_interruptions"], 1)
        self.assertEqual(totals["stream_state_interruptions"], 3)
        self.assertEqual(totals["new_stream_policy_rejections"], 1)

    def test_three_manual_samples_classified_correctly(self) -> None:
        manual_report = verify_manual_root(self.data_dir / "manual_cases")
        self.assertTrue(manual_report["ok"], json.dumps(manual_report, ensure_ascii=False, indent=2))
        self.assertEqual(manual_report["case_count"], 3)
        cases = {case["manual_classification"]["case_id"]: case for case in manual_report["cases"]}

        pass_checks = {
            check["stream_id"]: check
            for check in cases["manual-pass"]["manual_classification"]["stream_checks"]
        }
        self.assertEqual(pass_checks["str-mp-1"]["actual"]["decision"], "resumable")
        self.assertEqual(pass_checks["str-mp-1"]["actual"]["resume_offset_bytes"], 4242)
        self.assertEqual(pass_checks["str-mp-1"]["actual"]["reason_code"], "validation_passed_resume")

        timeout_checks = {
            check["stream_id"]: check
            for check in cases["manual-timeout-complete"]["manual_classification"]["stream_checks"]
        }
        timeout_complete = timeout_checks["str-mtc-1"]["actual"]
        self.assertEqual(timeout_complete["decision"], "complete")
        self.assertEqual(timeout_complete["reason_code"], "fully_acknowledged")
        self.assertIsNone(timeout_complete["interruption_reason"])

        pending_checks = {
            check["stream_id"]: check
            for check in cases["manual-validating-new"]["manual_classification"]["stream_checks"]
        }
        existing = pending_checks["str-mvn-existing"]["actual"]
        new_stream = pending_checks["str-mvn-new"]["actual"]
        self.assertEqual(existing["decision"], "pending")
        self.assertEqual(existing["reason_code"], "awaiting_path_validation")
        self.assertEqual(new_stream["decision"], "interrupted")
        self.assertEqual(new_stream["reason_code"], "stream_state_not_allowed")
        self.assertEqual(new_stream["interruption_reason"], "stream_state_not_allowed")

    def test_verify_output_directory_writes_pass_report(self) -> None:
        output = Path(self.temporary.name) / "output"
        persist_analysis(output, self.analysis)
        report = verify_output_dir(self.data_dir, output)
        self.assertTrue(report["ok"], json.dumps(report, ensure_ascii=False, indent=2))
        self.assertTrue((output / "verification_report.json").exists())

    def test_missing_validation_sample_remains_validating(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = generate_bundle(Path(temporary) / "no-validation", seed=20261207)
            write_json(data_dir / "validations.json", {"validations": []})
            bundle = load_bundle(data_dir)
            analysis = analyze_bundle(bundle)
            reference_report = compare_analysis(bundle, analysis)
            self.assertTrue(reference_report["ok"], json.dumps(reference_report["mismatches"], ensure_ascii=False))

            for connection in analysis["trajectory"]["connections"]:
                for migration in connection["migrations"]:
                    self.assertEqual(migration["status"], "validating")
                    self.assertIsNone(migration["validation"])

            decisions = {decision["stream_id"]: decision for decision in analysis["decisions"]["streams"]}
            self.assertEqual(decisions["str-1001"]["decision"], "pending")
            self.assertEqual(decisions["str-5003"]["decision"], "interrupted")
            self.assertEqual(decisions["str-5003"]["reason_code"], "stream_state_not_allowed")


class ReferenceMismatchTests(unittest.TestCase):
    def test_reports_first_inconsistent_connection_stream_and_basis(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = generate_bundle(Path(temporary) / "data", seed=20261207)
            bundle = load_bundle(data_dir)
            analysis = analyze_bundle(bundle)
            analysis["decisions"]["streams"][0]["resume_offset_bytes"] = 123456
            report = compare_analysis(bundle, analysis)
            self.assertFalse(report["ok"])
            first = report["first_mismatch"]
            self.assertIsNotNone(first)
            self.assertEqual(first["connection_id"], "conn-0001")
            self.assertEqual(first["stream_id"], "str-1001")
            self.assertIn("resume_offset_bytes", first["field_path"])
            self.assertTrue(first["basis"])


class CrashRecoveryTests(unittest.TestCase):
    def test_sigkill_resume_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            data_dir = generate_bundle(base / "dataset", seed=20261207)
            bundle = load_bundle(data_dir)
            run_id = f"run-{bundle.fingerprint[:16]}"
            output_dir = base / "output"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            command = [
                sys.executable,
                "-m",
                "h3_resume.cli",
                "analyze",
                "--input",
                str(data_dir),
                "--output",
                str(output_dir),
                "--no-verify",
                "--fault-after-migration",
                "mig-conn-0001-001",
            ]
            first = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(first.returncode, -9, first.stderr + first.stdout)
            database = output_dir / "state" / "h3_resume.sqlite3"
            self.assertTrue(database.exists())

            store = StateStore(database)
            try:
                self.assertEqual(store.migration_count(run_id), 1)
                self.assertEqual(store.completed_connection_ids(run_id), [])
            finally:
                store.close()

            resume_command = [
                sys.executable,
                "-m",
                "h3_resume.cli",
                "analyze",
                "--input",
                str(data_dir),
                "--output",
                str(output_dir),
            ]
            second = subprocess.run(resume_command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            store = StateStore(database)
            try:
                self.assertEqual(store.migration_count(run_id), 6)
                self.assertEqual(store.stream_verdict_count(run_id), 17)
                self.assertEqual(len(store.completed_connection_ids(run_id)), 6)
            finally:
                store.close()

            third = subprocess.run(resume_command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(third.returncode, 0, third.stdout + third.stderr)
            self.assertIn("恢复时跳过已完成连接", third.stdout)
            store = StateStore(database)
            try:
                self.assertEqual(store.migration_count(run_id), 6)
                self.assertEqual(store.stream_verdict_count(run_id), 17)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
