"""Acceptance tests for the deterministic release reviewer."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from release_reviewer.canonical import sha256_file  # noqa: E402
from release_reviewer.engine import review_batch  # noqa: E402
from release_reviewer.ledger import (  # noqa: E402
    NORMALIZED_TABLES,
    connect,
    export_batch,
    init_schema,
    query_artifact,
    replay_batch,
    store_batch,
)
from release_reviewer.policy import load_allowlist, load_policy  # noqa: E402
from release_reviewer.vectors import verify_signature_vectors  # noqa: E402


ARTIFACTS = ROOT / "samples" / "artifacts"
POLICY_PATH = ROOT / "samples" / "policy" / "admission_policy.json"
ALLOWLIST_PATH = ROOT / "samples" / "policy" / "dependency_allowlist.json"
VECTORS_PATH = ROOT / "samples" / "policy" / "signature_vectors.json"
EXPECTED_PATH = ROOT / "samples" / "expected-decisions.json"


class ReviewerAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.policy = load_policy(POLICY_PATH)
        cls.allowlist = load_allowlist(ALLOWLIST_PATH)
        cls.batch = review_batch(
            ARTIFACTS, cls.policy, cls.allowlist, POLICY_PATH, ALLOWLIST_PATH
        )
        cls.by_id = {
            artifact["artifact_id"]: artifact for artifact in cls.batch["artifacts"]
        }
        cls.expected = json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))

    def _new_db(self, directory: Path, name: str = "ledger.sqlite3") -> Path:
        return directory / name

    def _store(self, path: Path, batch: dict | None = None) -> dict:
        batch = batch or self.batch
        connection = connect(path)
        try:
            init_schema(connection)
            return store_batch(connection, batch)
        finally:
            connection.close()

    def _export(self, path: Path) -> dict:
        connection = connect(path)
        try:
            init_schema(connection)
            return export_batch(connection)
        finally:
            connection.close()

    def test_standard_signature_vectors(self) -> None:
        results = verify_signature_vectors(VECTORS_PATH)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(item["match"] for item in results))

    def test_expected_decision_matrix(self) -> None:
        expected_by_id = {
            item["artifact_id"]: item for item in self.expected["artifacts"]
        }
        self.assertEqual(set(expected_by_id), set(self.by_id))
        for artifact_id, expected in expected_by_id.items():
            artifact = self.by_id[artifact_id]
            self.assertEqual(
                artifact["decision"],
                expected["expected_decision"],
                f"{artifact_id} decision",
            )
            codes = {finding["code"] for finding in artifact["findings"]}
            self.assertTrue(
                set(expected["expected_findings"]).issubset(codes),
                f"{artifact_id} missing expected findings {expected['expected_findings']} in {codes}",
            )
        self.assertEqual(self.batch["summary"]["total"], 16)
        self.assertEqual(self.batch["summary"]["admit"], 3)
        self.assertEqual(self.batch["summary"]["manual_review"], 3)
        self.assertEqual(self.batch["summary"]["isolate"], 10)

    def test_content_digest_drift_records_fields(self) -> None:
        artifact = self.by_id["ENG-BORE-002"]
        finding = next(
            item for item in artifact["findings"] if item["code"] == "DIGEST_MISMATCH"
        )
        self.assertEqual(finding["error_code"], "E_DIG_001")
        self.assertEqual(finding["field"], "declared_sha256")
        self.assertNotEqual(finding["expected"], finding["actual"])
        actual_payload = ARTIFACTS / "ENG-BORE-002" / "payload.bin"
        self.assertEqual(finding["actual"], sha256_file(actual_payload))
        self.assertTrue(artifact["facts"]["signature"]["verified"])
        self.assertEqual(artifact["decision"], "isolate")

    def test_signature_truncation_missing_and_coverage(self) -> None:
        truncated = self.by_id["ENG-BORE-003"]
        finding = next(
            item for item in truncated["findings"] if item["code"] == "SIG_TRUNCATED"
        )
        self.assertEqual(finding["error_code"], "E_SIG_002")
        self.assertEqual(finding["field"], "signature.value")

        missing = self.by_id["MAT-ACCEPT-004"]
        finding = next(
            item for item in missing["findings"] if item["code"] == "SIG_MISSING"
        )
        self.assertEqual(finding["error_code"], "E_SIG_001")

        coverage = self.by_id["ENG-BORE-004"]
        finding = next(
            item
            for item in coverage["findings"]
            if item["code"] == "SIG_COVERAGE_MISMATCH"
        )
        self.assertEqual(finding["error_code"], "E_SIG_005")
        self.assertNotEqual(finding["expected"], finding["actual"])

        content = self.by_id["TASK-SIGN-004"]
        finding = next(
            item
            for item in content["findings"]
            if item["code"] == "SIG_CONTENT_MISMATCH"
        )
        self.assertEqual(finding["error_code"], "E_SIG_007")
        self.assertTrue(content["facts"]["signature"]["verified"])

    def test_provenance_anomaly_downgrades_valid_signature(self) -> None:
        artifact = self.by_id["TASK-SIGN-002"]
        self.assertTrue(artifact["facts"]["signature"]["verified"])
        self.assertEqual(artifact["decision"], "manual_review")
        self.assertIn(
            "PROV-REVIEW-ANY", {clause["rule_id"] for clause in artifact["clauses"]}
        )
        self.assertNotEqual(artifact["decision"], "admit")

    def test_dependency_violation_with_valid_signature(self) -> None:
        artifact = self.by_id["TASK-SIGN-003"]
        self.assertTrue(artifact["facts"]["signature"]["verified"])
        self.assertEqual(artifact["decision"], "isolate")
        dependency = next(
            item
            for item in artifact["findings"]
            if item["code"] == "DEP_NOT_ALLOWLISTED"
        )
        self.assertEqual(dependency["error_code"], "E_DEP_006")
        self.assertEqual(dependency["dependency"]["name"], "libunsafe")
        self.assertEqual(dependency["dependency"]["allowlist_clause"], "WL-DEFAULT")
        clause_ids = {clause["rule_id"] for clause in artifact["clauses"]}
        self.assertIn("DEP-REVIEW-ANY", clause_ids)
        self.assertIn("DEP-ISO-ALLOWLIST", clause_ids)
        self.assertTrue(artifact["conflict"])

    def test_policy_conflict_uses_strictest_outcome(self) -> None:
        artifact = self.by_id["MAT-ACCEPT-005"]
        self.assertEqual(artifact["decision"], "isolate")
        self.assertTrue(artifact["conflict"])
        self.assertEqual(artifact["resolution"], "maximum_strictness")
        clauses = {clause["rule_id"]: clause for clause in artifact["clauses"]}
        self.assertEqual(clauses["DEP-REVIEW-ANY"]["outcome"], "manual_review")
        self.assertEqual(clauses["DEP-ISO-DUPLICATE"]["outcome"], "isolate")
        self.assertEqual(artifact["clauses"][0]["rule_id"], "DEP-ISO-DUPLICATE")

    def test_manual_review_is_not_upgraded(self) -> None:
        for artifact_id in ("TASK-SIGN-002", "MAT-ACCEPT-006", "MAT-ACCEPT-007"):
            artifact = self.by_id[artifact_id]
            self.assertEqual(artifact["decision"], "manual_review")
            self.assertTrue(
                all(clause["outcome"] != "admit" for clause in artifact["clauses"])
            )

    def test_incomplete_inputs_are_isolated_without_aborting_batch(self) -> None:
        self.assertEqual(self.batch["summary"]["total"], 16)
        self.assertEqual(self.by_id["MAT-ACCEPT-003"]["decision"], "isolate")
        self.assertIn(
            "PROV_EMPTY",
            {item["code"] for item in self.by_id["MAT-ACCEPT-003"]["findings"]},
        )
        self.assertIn(
            "DEP_MATERIALS_UNAVAILABLE",
            {item["code"] for item in self.by_id["MAT-ACCEPT-003"]["findings"]},
        )
        self.assertTrue(self.by_id["ENG-BORE-001"]["facts"]["signature"]["verified"])
        self.assertEqual(self.by_id["ENG-BORE-001"]["decision"], "admit")
        self.assertEqual(
            {item["code"] for item in self.by_id["MAT-ACCEPT-005"]["findings"]},
            {"DEP_DUPLICATE", "DEP_LICENSE_MISSING"},
        )
        self.assertEqual(self.by_id["MAT-ACCEPT-002"]["decision"], "isolate")
        self.assertIn(
            "DEP_LICENSE_MISSING",
            {item["code"] for item in self.by_id["MAT-ACCEPT-002"]["findings"]},
        )

    def test_build_number_back_reference_and_identity_mismatch(self) -> None:
        unlinked = self.by_id["MAT-ACCEPT-007"]
        self.assertEqual(unlinked["decision"], "manual_review")
        self.assertIn(
            "PROV_BUILD_UNLINKED",
            {item["code"] for item in unlinked["findings"]},
        )

        identity = self.by_id["MAT-ACCEPT-008"]
        self.assertEqual(identity["decision"], "isolate")
        findings = [
            item
            for item in identity["findings"]
            if item["code"] == "PROV_FIELD_MISMATCH"
            and item["field"] == "artifact.sha256"
        ]
        self.assertEqual(len(findings), 1)
        self.assertIn(
            "PROV-ISO-IDENTITY",
            {clause["rule_id"] for clause in identity["clauses"]},
        )

    def test_ledger_is_deterministic_across_runs_and_databases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._store(root / "a.sqlite3")
            self._store(root / "b.sqlite3")
            first = self._export(root / "a.sqlite3")
            second = self._export(root / "b.sqlite3")
            self.assertEqual(first, second)

            self._store(root / "a.sqlite3")
            third = self._export(root / "a.sqlite3")
            self.assertEqual(first, third)
            self.assertEqual(
                first["batch"]["ledger_head"], second["batch"]["ledger_head"]
            )
            self.assertEqual(
                first["batch"]["ledger_digest"], second["batch"]["ledger_digest"]
            )

    def test_replay_rebuilds_after_intermediate_tables_are_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            self._store(db_path)
            connection = connect(db_path)
            try:
                before = export_batch(connection)
                for table in NORMALIZED_TABLES:
                    connection.execute(f"DELETE FROM {table}")
                connection.commit()
            finally:
                connection.close()

            connection = connect(db_path)
            try:
                replay = replay_batch(connection, rebuild=True)
                after = export_batch(connection)
            finally:
                connection.close()
            self.assertTrue(replay["chain_valid"])
            self.assertTrue(replay["all_match"])
            self.assertTrue(replay["rebuilt"])
            self.assertEqual(before["artifacts"], after["artifacts"])
            self.assertEqual(before["evidence_steps"], after["evidence_steps"])
            self.assertEqual(before["dependency_risks"], after["dependency_risks"])
            self.assertEqual(before["ledger"], after["ledger"])

    def test_tampered_ledger_fails_hash_chain_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            self._store(db_path)
            connection = connect(db_path)
            try:
                connection.execute(
                    "UPDATE ledger_entries SET payload_json = payload_json || ' ' WHERE seq = 2"
                )
                connection.commit()
                replay = replay_batch(connection)
            finally:
                connection.close()
        self.assertFalse(replay["chain_valid"])
        self.assertFalse(replay["all_match"])
        self.assertIn("哈希不匹配", replay["chain_message"])

    def test_duplicate_artifact_ids_are_isolated_without_aborting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifacts_root = Path(tmp) / "artifacts"
            for directory in ("copy-a", "copy-b"):
                shutil.copytree(
                    ARTIFACTS / "ENG-BORE-001", artifacts_root / directory
                )
            batch = review_batch(
                artifacts_root, self.policy, self.allowlist, POLICY_PATH, ALLOWLIST_PATH
            )
            self.assertEqual(batch["summary"]["total"], 2)
            ids = {item["artifact_id"] for item in batch["artifacts"]}
            self.assertEqual(
                ids, {"ENG-BORE-001#copy-a", "ENG-BORE-001#copy-b"}
            )
            for artifact in batch["artifacts"]:
                self.assertEqual(artifact["decision"], "isolate")
                self.assertIn(
                    "INPUT_ARTIFACT_ID_DUPLICATE",
                    {finding["code"] for finding in artifact["findings"]},
                )
            db_path = Path(tmp) / "ledger.sqlite3"
            self._store(db_path, batch)
            exported = self._export(db_path)
            self.assertEqual(exported["batch"]["summary"]["total"], 2)

    def test_query_returns_single_artifact_evidence_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            self._store(db_path)
            connection = connect(db_path)
            try:
                result = query_artifact(connection, "TASK-SIGN-003")
            finally:
                connection.close()
        self.assertEqual(result["artifact"]["artifact_id"], "TASK-SIGN-003")
        self.assertEqual(result["artifact"]["decision"], "isolate")
        self.assertTrue(result["evidence_steps"])
        self.assertEqual(
            result["dependency_risks"][0]["dependency"]["name"], "libunsafe"
        )
        self.assertTrue(result["ledger"])
        self.assertTrue(
            all(item["artifact_id"] == "TASK-SIGN-003" for item in result["ledger"])
        )

    def test_cli_run_query_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "ledger.sqlite3"
            export_path = root / "export.json"
            run = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "review.py"),
                    "run",
                    "--db",
                    str(db_path),
                    "--export",
                    str(export_path),
                    "--quiet",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(export_path.is_file())

            query = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "review.py"),
                    "query",
                    "--db",
                    str(db_path),
                    "--artifact",
                    "ENG-BORE-002",
                    "--json",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(query.returncode, 0, query.stderr)
            query_payload = json.loads(query.stdout)
            self.assertEqual(query_payload["artifact"]["decision"], "isolate")

            replay = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "review.py"),
                    "replay",
                    "--db",
                    str(db_path),
                    "--clear-intermediate",
                    "--rebuild",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertIn("全部一致", replay.stdout)
            self.assertIn("重建中间表: 是", replay.stdout)


if __name__ == "__main__":
    unittest.main()
