from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from session_recovery_kernel.http_server import create_diagnostic_server
from session_recovery_kernel.kernel import PersistentSessionKernel
from session_recovery_kernel.reference_sim import (
    compare_with_reference,
    run_reference,
)
from session_recovery_kernel.reporting import (
    build_recovery_report,
    build_verification_report,
)
from session_recovery_kernel.sample_generator import (
    generate_stream,
    load_stream,
    write_stream,
)


def _event(
    stream_index: int,
    session_id: str,
    event_seq: int,
    acknowledge: bool = False,
) -> dict:
    return {
        "stream_index": stream_index,
        "device_id": f"device-{session_id}",
        "session_id": session_id,
        "event_seq": event_seq,
        "event_type": (
            "completion_confirmed"
            if acknowledge
            else "layer_state_changed"
        ),
        "command": {
            "action": "confirm_complete" if acknowledge else "apply_layer",
            "layer": event_seq,
            "command_id": f"{session_id}-cmd-{event_seq:04d}",
        },
        "ack_requested": acknowledge,
    }


def _operation(
    op_seq: int,
    after_stream_index: int,
    action: str,
    session_id: str,
) -> dict:
    return {
        "op_seq": op_seq,
        "after_stream_index": after_stream_index,
        "action": action,
        "session_id": session_id,
    }


class KernelAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

    def _db(self, name: str = "kernel.sqlite3") -> Path:
        return self.root / name

    def _sample(self, name: str = "stream.json") -> tuple[Path, dict]:
        path = self.root / name
        stream = generate_stream()
        write_stream(stream, path)
        return path, stream

    def _disconnect_index(self, stream: dict, session_id: str) -> int:
        return next(
            int(op["after_stream_index"])
            for op in stream["operations"]
            if op["action"] == "disconnect"
            and op["session_id"] == session_id
        )

    def test_fixed_seed_generation_is_reproducible(self) -> None:
        first = generate_stream(20261202)
        second = generate_stream(20261202)
        self.assertEqual(first, second)
        self.assertEqual(first["seed"], 20261202)
        self.assertEqual(len(first["events"]), 72)

        last_seq: dict[str, int] = {}
        for expected_index, event in enumerate(first["events"]):
            self.assertEqual(event["stream_index"], expected_index)
            previous = last_seq.get(event["session_id"], 0)
            self.assertEqual(event["event_seq"], previous + 1)
            last_seq[event["session_id"]] = event["event_seq"]
            self.assertIn("command", event)
            self.assertIn("command_id", event["command"])

        actions = {op["action"] for op in first["operations"]}
        self.assertEqual(actions, {"disconnect", "reconnect"})

    def test_schema_separates_sequence_and_command_payload(self) -> None:
        kernel = PersistentSessionKernel(self._db())
        stream = generate_stream()
        kernel.advance_stream(stream, until_index=12)
        with sqlite3.connect(kernel.db_path) as conn:
            columns = {
                row[1]
                for row in conn.execute(
                    "PRAGMA table_info(unacked_events)"
                ).fetchall()
            }
            self.assertIn("event_seq", columns)
            self.assertIn("command_json", columns)
            self.assertIn("position", columns)
            self.assertIn("replay_state", columns)
            row = conn.execute(
                """
                SELECT event_seq, command_json
                  FROM unacked_events
                 LIMIT 1
                """
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertIsInstance(row[0], int)
            self.assertIn("command_id", json.loads(row[1]))

    def test_disconnect_freezes_point_and_skips_arrivals(self) -> None:
        stream = {
            "events": [
                _event(0, "s1", 1),
                _event(1, "s1", 2),
                _event(2, "s1", 3),
            ],
            "operations": [
                _operation(1, 0, "disconnect", "s1"),
                _operation(2, 2, "reconnect", "s1"),
            ],
        }
        kernel = PersistentSessionKernel(self._db())
        kernel.process_stream_step(stream, 0)

        state = kernel.get_session("s1")
        self.assertFalse(state["connected"])
        self.assertEqual(state["last_ack_seq"], 0)
        self.assertEqual(state["frozen_ack_seq"], 0)
        self.assertIsNotNone(state["frozen_at"])
        self.assertEqual(
            [event["event_seq"] for event in state["pending_queue"]], [1]
        )
        self.assertIsNotNone(state["latest_snapshot"])
        with self.assertRaisesRegex(ValueError, "frozen"):
            kernel.acknowledge("s1", 1)

        kernel.process_stream_step(stream, 1)
        state = kernel.get_session("s1")
        self.assertEqual(
            [event["event_seq"] for event in state["pending_queue"]], [1]
        )
        self.assertEqual(state["skipped_while_frozen"], 1)

        kernel.process_stream_step(stream, 2)
        state = kernel.get_session("s1")
        self.assertTrue(state["connected"])
        self.assertEqual(
            [event["event_seq"] for event in state["pending_queue"]],
            [1, 2, 3],
        )
        self.assertEqual(state["skipped_while_frozen"], 2)
        self.assertEqual(
            state["episodes"][0]["replay_sequence"], [1, 2, 3]
        )

        verification = build_verification_report(kernel, stream)
        self.assertTrue(verification["ok"], verification["mismatches"])

    def test_reconnect_never_replays_same_sequence_twice(self) -> None:
        stream = {
            "events": [
                _event(0, "s1", 1),
                _event(1, "s1", 2),
                _event(2, "s1", 3),
                _event(3, "s1", 4),
            ],
            "operations": [
                _operation(1, 1, "disconnect", "s1"),
                _operation(2, 1, "reconnect", "s1"),
                _operation(3, 2, "disconnect", "s1"),
                _operation(4, 2, "reconnect", "s1"),
            ],
        }
        kernel = PersistentSessionKernel(self._db())
        kernel.advance_stream(stream)

        state = kernel.get_session("s1")
        self.assertEqual(len(state["episodes"]), 2)
        self.assertEqual(state["episodes"][0]["replay_sequence"], [1, 2])
        self.assertEqual(state["episodes"][1]["replay_sequence"], [3])
        all_replayed = [
            seq
            for episode in state["episodes"]
            for seq in episode["replay_sequence"]
        ]
        self.assertEqual(all_replayed, sorted(set(all_replayed)))

        verification = build_verification_report(kernel, stream)
        self.assertTrue(verification["ok"], verification["mismatches"])

        report = build_recovery_report(kernel)
        session_report = report["sessions"][0]
        self.assertEqual(session_report["replay_sequence"], [1, 2, 3])
        self.assertTrue(session_report["consistency"]["ok"])

    def test_full_sample_matches_independent_reference(self) -> None:
        kernel = PersistentSessionKernel(self._db())
        stream = generate_stream()
        kernel.advance_stream(stream)
        reference = run_reference(stream)
        comparison = compare_with_reference(kernel.list_sessions(), reference)
        self.assertTrue(comparison["ok"], comparison["mismatches"])
        self.assertEqual(comparison["mismatch_count"], 0)

        report = build_recovery_report(kernel)
        self.assertTrue(report["summary"]["all_consistent"])
        self.assertEqual(report["summary"]["session_count"], 4)
        for session in report["sessions"]:
            self.assertEqual(
                session["replay_event_count"],
                len(session["replay_sequence"]),
            )
            self.assertIn(session["order_check"], {"PASS", "REPAIRED"})
            self.assertEqual(
                session["pending_event_count"],
                len(session["pending_queue"]),
            )

    def test_duplicate_and_reversed_queue_is_repaired_before_replay(self) -> None:
        _, stream = self._sample()
        session_id = "job-1002"
        disconnect_index = self._disconnect_index(stream, session_id)
        kernel = PersistentSessionKernel(self._db())
        kernel.advance_stream(stream, until_index=disconnect_index)

        before = kernel.get_session(session_id)
        self.assertFalse(before["connected"])
        queue_sequences = [
            event["event_seq"] for event in before["pending_queue"]
        ]
        self.assertGreaterEqual(len(queue_sequences), 2)
        kernel.inject_queue_corruption(
            session_id,
            duplicate_seq=queue_sequences[0],
            reverse=True,
        )

        kernel.advance_stream(stream)
        after = kernel.get_session(session_id)
        repaired_episode = next(
            episode
            for episode in after["episodes"]
            if episode["order_check"] == "REPAIRED"
        )
        self.assertEqual(repaired_episode["deduplicated_count"], 1)
        self.assertTrue(
            any(
                anomaly["anomaly_type"] == "DUPLICATE_EVENT_SEQ"
                for anomaly in repaired_episode["event_anomalies"]
            )
        )
        self.assertTrue(
            any(
                anomaly["anomaly_type"] == "OUT_OF_ORDER_EVENT_SEQ"
                for anomaly in repaired_episode["event_anomalies"]
            )
        )
        replay_sequence = repaired_episode["replay_sequence"]
        self.assertEqual(replay_sequence, sorted(set(replay_sequence)))

        verification = build_verification_report(kernel, stream)
        self.assertTrue(verification["ok"], verification["mismatches"])

    def test_report_contains_reference_mismatch_attribution(self) -> None:
        _, stream = self._sample()
        kernel = PersistentSessionKernel(self._db())
        kernel.advance_stream(stream)
        sessions = kernel.list_sessions()
        target = next(
            session
            for session in sessions
            if session["episodes"]
            and session["episodes"][0]["replay_sequence"]
        )
        episode = target["episodes"][0]
        expected_seq = episode["replay_sequence"][0]

        with sqlite3.connect(kernel.db_path) as conn:
            conn.execute(
                """
                UPDATE recovery_episodes
                   SET replay_sequence_json = ?, replay_count = 1
                 WHERE episode_id = ?
                """,
                (json.dumps([999]), episode["episode_id"]),
            )
            conn.commit()

        verification = build_verification_report(kernel, stream)
        self.assertFalse(verification["ok"])
        mismatch = next(
            item
            for item in verification["mismatches"]
            if item["session_id"] == target["session_id"]
            and item.get("attempt_no") == episode["attempt_no"]
        )
        self.assertIn(
            mismatch["mismatch_type"],
            {"REPLAY_ORDER_MISMATCH", "EXTRA_REPLAY_EVENT"},
        )
        self.assertIn(
            expected_seq,
            {mismatch.get("kernel_event_seq"), mismatch.get("reference_event_seq")},
        )

    def test_forced_termination_then_restart_resumes_from_committed_cursor(
        self,
    ) -> None:
        _, stream = self._sample()
        db_path = self._db("crash.sqlite3")
        stream_path = self.root / "stream.json"
        report_path = self.root / "report.json"
        verification_path = self.root / "verification.json"

        crash = subprocess.run(
            [
                sys.executable,
                str(PROJECT_DIR / "main.py"),
                "run",
                "--db",
                str(db_path),
                "--stream",
                str(stream_path),
                "--fresh",
                "--crash-at-index",
                "30",
                "--quiet",
                "--report",
                str(report_path),
                "--verification-report",
                str(verification_path),
            ],
            cwd=PROJECT_DIR,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(crash.returncode, 137, crash.stderr)

        restarted = PersistentSessionKernel(db_path)
        self.assertEqual(restarted.last_stream_index(), 30)
        recovery_plan = restarted.recovery_plan()
        self.assertTrue(recovery_plan)
        for plan in recovery_plan:
            self.assertEqual(
                plan["replay_from"], plan["recovery_point"] + 1
            )
            self.assertTrue(
                all(
                    seq > plan["recovery_point"]
                    for seq in plan["queued_sequences"]
                )
            )
        with sqlite3.connect(db_path) as conn:
            frozen_sessions = conn.execute(
                "SELECT session_id, last_ack_seq FROM sessions WHERE connected = 0"
            ).fetchall()
            self.assertTrue(frozen_sessions)
            for session_id, ack_seq in frozen_sessions:
                queue_seqs = [
                    row[0]
                    for row in conn.execute(
                        """
                        SELECT event_seq FROM unacked_events
                         WHERE session_id = ? ORDER BY event_seq
                        """,
                        (session_id,),
                    ).fetchall()
                ]
                self.assertTrue(all(seq > ack_seq for seq in queue_seqs))

        resumed = subprocess.run(
            [
                sys.executable,
                str(PROJECT_DIR / "main.py"),
                "run",
                "--db",
                str(db_path),
                "--stream",
                str(stream_path),
                "--quiet",
                "--report",
                str(report_path),
                "--verification-report",
                str(verification_path),
            ],
            cwd=PROJECT_DIR,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        verification = json.loads(verification_path.read_text(encoding="utf-8"))
        self.assertTrue(verification["ok"], verification["mismatches"])
        self.assertEqual(verification["mismatches"], [])

    def test_http_diagnostics_are_consistent_and_preserve_replay_order(
        self,
    ) -> None:
        _, stream = self._sample()
        session_id = "job-1002"
        disconnect_index = self._disconnect_index(stream, session_id)
        db_path = self._db("http.sqlite3")
        kernel = PersistentSessionKernel(db_path)
        kernel.advance_stream(stream, until_index=disconnect_index)

        server = create_diagnostic_server(str(db_path), port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base_url = f"http://127.0.0.1:{server.server_port}"

        def request(path: str, method: str = "GET", body: dict | None = None):
            data = None
            headers = {}
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(
                base_url + path,
                data=data,
                headers=headers,
                method=method,
            )
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8")
                )

        status, queue_response = request(
            f"/sessions/{session_id}/queue"
        )
        self.assertEqual(status, 200)
        direct = kernel.get_queue(session_id)
        self.assertEqual(
            queue_response["last_ack_seq"], direct["last_ack_seq"]
        )
        self.assertEqual(
            queue_response["pending_queue"], direct["pending_queue"]
        )
        expected_replay = [
            event["event_seq"]
            for event in direct["pending_queue"]
            if event["replay_state"] == 0
            and event["event_seq"] > direct["last_ack_seq"]
        ]

        status, reconnect_response = request(
            f"/sessions/{session_id}/reconnect", method="POST", body={}
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            reconnect_response["result"]["replay_sequence"],
            expected_replay,
        )
        self.assertEqual(
            reconnect_response["session"]["connected"], True
        )
        status, repeated_response = request(
            f"/sessions/{session_id}/reconnect", method="POST", body={}
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            repeated_response["result"]["replay_sequence"], []
        )

        status, disconnect_response = request(
            f"/sessions/{session_id}/disconnect", method="POST", body={}
        )
        self.assertEqual(status, 200)
        self.assertFalse(disconnect_response["session"]["connected"])
        self.assertEqual(
            disconnect_response["session"]["frozen_ack_seq"],
            disconnect_response["session"]["last_ack_seq"],
        )
        status, final_reconnect = request(
            f"/sessions/{session_id}/reconnect", method="POST", body={}
        )
        self.assertEqual(status, 200)
        self.assertEqual(final_reconnect["result"]["replay_sequence"], [])

        kernel.advance_stream(stream)
        verification = build_verification_report(kernel, stream)
        self.assertTrue(verification["ok"], verification["mismatches"])
        report = build_recovery_report(kernel)
        self.assertTrue(report["summary"]["all_consistent"])


if __name__ == "__main__":
    unittest.main()
