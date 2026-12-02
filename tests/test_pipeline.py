from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ranch_ops.analysis import FILES, analyze_inputs
from ranch_ops.config import DEFAULT_SEED
from ranch_ops.database import build_snapshot
from ranch_ops.generator import write_workspace
from ranch_ops.util import sha256_file
from ranch_ops.verify import verify_snapshot


def build_workspace(root: Path) -> tuple[Path, Path, Path, dict]:
    topology = root / "topology.json"
    samples = root / "samples"
    database = root / "ranch_snapshot.sqlite"
    write_workspace(topology, samples, seed=DEFAULT_SEED)
    result = analyze_inputs(topology, samples, seed=DEFAULT_SEED)
    build_snapshot(
        result,
        database,
        topology_path=topology,
        samples_dir=samples,
        seed=DEFAULT_SEED,
    )
    return topology, samples, database, result


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temp = tempfile.TemporaryDirectory(prefix="ranch-tests-")
        cls.root = Path(cls._temp.name)
        (
            cls.topology,
            cls.samples,
            cls.database,
            cls.result,
        ) = build_workspace(cls.root / "main")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temp.cleanup()

    def connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.database))
        connection.row_factory = sqlite3.Row
        return connection

    def test_generator_is_reproducible(self) -> None:
        first = self.root / "gen-a"
        second = self.root / "gen-b"
        write_workspace(first / "topology.json", first / "samples", DEFAULT_SEED)
        write_workspace(second / "topology.json", second / "samples", DEFAULT_SEED)
        self.assertEqual(
            sha256_file(first / "topology.json"),
            sha256_file(second / "topology.json"),
        )
        for name in FILES.values():
            self.assertEqual(
                sha256_file(first / "samples" / name),
                sha256_file(second / "samples" / name),
            )

    def test_snapshot_is_byte_identical(self) -> None:
        other = self.root / "repeat"
        _topology, _samples, database, _result = build_workspace(other)
        self.assertEqual(
            sha256_file(self.database),
            sha256_file(database),
        )

    def test_event_and_barn_backtrace_views(self) -> None:
        connection = self.connection()
        try:
            row = connection.execute(
                "SELECT * FROM v_event_report WHERE event_id = 'EVT-B02-002'"
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["barn_id"], "B02")
            self.assertEqual(row["link_state"], "down")
            self.assertEqual(row["loss_pct"], 100.0)
            self.assertEqual(row["fault_type"], "NETWORK_INTERRUPTION")

            barn_rows = connection.execute(
                "SELECT * FROM v_barn_affected_individuals "
                "WHERE barn_id = 'B02' AND event_id = 'EVT-B02-002' "
                "ORDER BY individual_id"
            ).fetchall()
            self.assertEqual(
                [row["individual_id"] for row in barn_rows],
                ["C-B02-001", "C-B02-002", "C-B02-003"],
            )
            batch_rows = connection.execute(
                "SELECT * FROM v_event_affected_batches "
                "WHERE event_id = 'EVT-B02-002'"
            ).fetchall()
            self.assertEqual([row["batch_id"] for row in batch_rows], ["FB-B02-01"])
        finally:
            connection.close()

    def test_fault_scenarios_and_state_transitions(self) -> None:
        connection = self.connection()
        try:
            faults = {
                row["event_id"]: row["fault_type"]
                for row in connection.execute(
                    "SELECT event_id, fault_type FROM event_attributions"
                )
            }
            self.assertEqual(faults["EVT-B01-002"], "NETWORK_INTERRUPTION")
            self.assertEqual(faults["EVT-B02-002"], "NETWORK_INTERRUPTION")
            self.assertEqual(faults["EVT-B03-002"], "DEVICE_FAILURE")
            self.assertEqual(faults["EVT-B04-002"], "DATA_ANOMALY")
            self.assertEqual(faults["EVT-B01-003"], "DATA_ANOMALY")
            self.assertEqual(faults["EVT-B04-004"], "DATA_ANOMALY")

            transitions = connection.execute(
                "SELECT logical_time, from_state, to_state FROM link_transitions "
                "WHERE link_id = 'L-B02' ORDER BY logical_time"
            ).fetchall()
            self.assertEqual(
                [(row["logical_time"], row["from_state"], row["to_state"]) for row in transitions],
                [
                    (0, "unknown", "normal"),
                    (120, "normal", "degraded"),
                    (130, "degraded", "down"),
                    (155, "down", "degraded"),
                    (165, "degraded", "normal"),
                ],
            )
        finally:
            connection.close()

    def test_same_time_samples_are_aggregated_deterministically(self) -> None:
        state = next(
            row
            for row in self.result["link_states"]
            if row["link_id"] == "L-B02" and row["logical_time"] == 130
        )
        sample_ids = json.loads(state["current_sample_ids_json"])
        self.assertEqual(sample_ids, sorted(sample_ids))
        self.assertEqual(state["bucket_sample_count"], len(sample_ids))
        self.assertEqual(state["consecutive_failures"], 3)

    def test_data_conflict_does_not_spread_to_identity_barn(self) -> None:
        connection = self.connection()
        try:
            rows = connection.execute(
                "SELECT DISTINCT barn_id FROM event_affected_entities "
                "WHERE event_id = 'EVT-B04-002'"
            ).fetchall()
            self.assertEqual([row["barn_id"] for row in rows], ["B04"])
            identity = connection.execute(
                "SELECT barn_id FROM identity_records "
                "WHERE record_id = (SELECT identity_record_id FROM event_measurements "
                "WHERE event_id = 'EVT-B04-002')"
            ).fetchone()
            self.assertEqual(identity["barn_id"], "B03")
        finally:
            connection.close()

    def test_validation_issues_are_locatable_and_continue(self) -> None:
        connection = self.connection()
        try:
            issues = connection.execute(
                "SELECT * FROM validation_issues"
            ).fetchall()
            codes = {row["error_code"] for row in issues}
            self.assertTrue(
                {"E_REQUIRED_FIELD", "E_TIME_ORDER", "E_BARN_CONFLICT"} <= codes
            )
            for row in issues:
                self.assertTrue(row["source_file"])
                self.assertTrue(row["source_locator"])
                self.assertTrue(row["record_id"] or row["entity_type"])
            rejected = connection.execute(
                "SELECT * FROM feeding_events WHERE processing_status = 'rejected'"
            ).fetchall()
            self.assertEqual([row["event_id"] for row in rejected], ["EVT-BAD-001"])
            accepted = connection.execute(
                "SELECT COUNT(*) FROM event_measurements "
                "WHERE measurement_status != 'event_rejected'"
            ).fetchone()[0]
            self.assertEqual(accepted, 11)
        finally:
            connection.close()

    def test_recovery_order_uses_urgency_and_impact(self) -> None:
        connection = self.connection()
        try:
            rows = connection.execute(
                "SELECT rank, event_id, priority_score, urgency "
                "FROM recovery_recommendations ORDER BY rank"
            ).fetchall()
            self.assertEqual(
                [row["rank"] for row in rows],
                list(range(1, len(rows) + 1)),
            )
            scores = [row["priority_score"] for row in rows]
            self.assertEqual(scores, sorted(scores, reverse=True))
            self.assertEqual(rows[0]["urgency"], 3)
            self.assertEqual(rows[0]["event_id"], "EVT-B02-002")
        finally:
            connection.close()

    def test_independent_reference_verification(self) -> None:
        report = verify_snapshot(self.database, self.topology, self.samples)
        self.assertTrue(report["ok"], report["failures"])
        self.assertGreater(report["checks"], 200)

    def test_topology_conflicts_are_not_usable(self) -> None:
        connection = self.connection()
        try:
            rows = connection.execute(
                "SELECT device_id FROM devices WHERE usable = 0 ORDER BY device_id"
            ).fetchall()
            self.assertIn("RDR-X01", {row["device_id"] for row in rows})
            individuals = connection.execute(
                "SELECT individual_id FROM individuals WHERE usable = 0"
            ).fetchall()
            self.assertIn("C-X-001", {row["individual_id"] for row in individuals})
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
