from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from spectral_orchestrator.engine import OrchestratorEngine


def _advance_n(engine: OrchestratorEngine, count: int) -> list[dict]:
    results = []
    for _ in range(count):
        results.append(engine.advance())
    return results


def test_corrupt_latest_checkpoint_falls_back_without_replaying_committed_samples(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "state.db"
    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        _advance_n(engine, 3)
        fallback_cursor = int(engine.state["cursor"])
        fallback_version = int(engine.state["checkpoint_version"])
        intervals_before = {
            member_id: [list(interval) for interval in member["consumed_intervals"]]
            for member_id, member in engine.state["members"].items()
        }
        _advance_n(engine, 1)
        committed_cursor = int(engine.state["cursor"])
        committed_version = int(engine.state["checkpoint_version"])
    finally:
        engine.close()

    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "UPDATE checkpoints SET checksum = ? WHERE version = ?",
            ("0" * 64, committed_version),
        )
        connection.commit()
    finally:
        connection.close()

    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        assert engine.restore_result.fallback_used
        assert engine.state["checkpoint_version"] == fallback_version
        assert int(engine.state["cursor"]) == fallback_cursor
        assert int(engine.state["cursor"]) < committed_cursor
        restored_intervals = {
            member_id: member["consumed_intervals"]
            for member_id, member in engine.state["members"].items()
        }
        assert restored_intervals == intervals_before
        assert engine.report()["verification"]["all_passed"]
        for check in engine.report()["verification"]["checks"]:
            assert check["passed"]

        next_result = engine.advance()
        assert next_result["sequence"] == committed_version
        assert next_result["training"]["position_start"] == engine.state[
            "history"
        ][-1]["cursor_before_training"]
        assert engine.report()["verification"]["all_passed"]
        assert engine.store.list_audit()
    finally:
        engine.close()


def test_structurally_incomplete_checkpoint_is_rejected(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "state.db"
    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        _advance_n(engine, 2)
        fallback_version = int(engine.state["checkpoint_version"])
        _advance_n(engine, 1)
        incomplete_version = int(engine.state["checkpoint_version"])
    finally:
        engine.close()

    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT payload FROM checkpoints WHERE version = ?",
            (incomplete_version,),
        ).fetchone()
        snapshot = json.loads(row[0])
        snapshot.pop("stats")
        payload = json.dumps(
            snapshot,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        checksum = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        connection.execute(
            """
            UPDATE checkpoints
            SET payload = ?, checksum = ?, payload_bytes = ?
            WHERE version = ?
            """,
            (payload, checksum, len(payload.encode("utf-8")), incomplete_version),
        )
        connection.commit()
    finally:
        connection.close()

    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        assert engine.restore_result.fallback_used
        assert engine.state["checkpoint_version"] == fallback_version
        assert engine.restore_result.fallback_reason == "checkpoint payload is incomplete"
        assert engine.report()["verification"]["all_passed"]
    finally:
        engine.close()


def _run_cli_advance(
    data_dir: Path,
    db_path: Path,
    failpoint: str | None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if failpoint is not None:
        env["GSB_FAILPOINT"] = failpoint
    repository_root = Path(__file__).resolve().parents[1]
    command = [
        sys.executable,
        "-m",
        "spectral_orchestrator",
        "advance",
        "--data-dir",
        str(data_dir),
        "--db",
        str(db_path),
    ]
    return subprocess.run(
        command,
        cwd=repository_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_kill_before_checkpoint_commit_rolls_back_transaction(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "state.db"
    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        engine.advance()
        version_before = engine.state["checkpoint_version"]
        cursor_before = engine.state["cursor"]
    finally:
        engine.close()

    result = _run_cli_advance(
        generated_inputs,
        db_path,
        "checkpoint_before_commit",
    )
    assert result.returncode == 86, result.stderr

    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        assert engine.state["checkpoint_version"] == version_before
        assert engine.state["cursor"] == cursor_before
        assert not engine.restore_result.fallback_used
        next_result = engine.advance()
        assert next_result["sequence"] == version_before + 1
        assert engine.report()["verification"]["all_passed"]
    finally:
        engine.close()


def test_kill_after_checkpoint_commit_recovers_new_checkpoint(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "state.db"
    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        version_before = engine.state["checkpoint_version"]
    finally:
        engine.close()

    result = _run_cli_advance(
        generated_inputs,
        db_path,
        "checkpoint_after_commit",
    )
    assert result.returncode == 86, result.stderr

    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        assert engine.state["checkpoint_version"] == version_before + 1
        assert not engine.restore_result.fallback_used
        assert engine.report()["verification"]["all_passed"]
    finally:
        engine.close()

