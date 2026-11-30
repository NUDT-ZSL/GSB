from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from aqua_expand.codec import sha256_hex, xor_bytes
from aqua_expand.engine import ExpansionEngine
from aqua_expand.errors import VersionConflictError
from aqua_expand.parser import parse_inputs
from aqua_expand.planner import ExpansionPlanner
from aqua_expand.storage import SQLiteRepository


def _parity(values: list[str], length: int = 4) -> str:
    return xor_bytes([value.encode("utf-8") for value in values], length).hex()


def _layout_payload(
    *,
    version: int = 1,
    disk_count: int = 3,
    added_disks: int = 2,
    corrupt_blocks: set[str] | None = None,
    missing_blocks: set[str] | None = None,
) -> dict:
    corrupt_blocks = corrupt_blocks or set()
    missing_blocks = missing_blocks or set()
    values = [
        ["DO01", "PH01"],
        ["WT01", "TU01"],
        ["DO02", "PH02"],
        ["WT02", "TU02"],
    ]
    stripes = []
    for stripe_no, data_values in enumerate(values):
        parity_disk = (2 - stripe_no % 3) % 3
        data_disks = [(parity_disk + 1 + offset) % 3 for offset in range(2)]
        data_blocks = []
        for position, value in enumerate(data_values):
            block_id = f"s{stripe_no}-d{position}"
            block = {
                "block_id": block_id,
                "position": position,
                "disk_id": data_disks[position],
                "logical_offset": stripe_no * 8 + position * 4,
                "length": 4,
                "content_hex": value.encode("utf-8").hex(),
            }
            if block_id in corrupt_blocks:
                block["stored_hex"] = "00000000"
            if block_id in missing_blocks:
                block["missing"] = True
            data_blocks.append(block)
        stripes.append(
            {
                "stripe_id": stripe_no,
                "disk_ids": list(range(3)),
                "width": 3,
                "data_blocks": data_blocks,
                "parity_block": {
                    "block_id": f"s{stripe_no}-p",
                    "position": 2,
                    "disk_id": parity_disk,
                    "logical_offset": stripe_no * 8,
                    "length": 4,
                    "data_hex": _parity(data_values),
                },
            }
        )
    return {
        "volume_id": "pond-vol-1",
        "layout_version": version,
        "disk_count": disk_count,
        "added_disks": added_disks,
        "chunk_size": 4,
        "stripes": stripes,
    }


def _write_inputs(
    root: Path,
    *,
    layout: dict | None = None,
    snapshots: dict | None = None,
    writes: dict | None = None,
) -> tuple[Path, Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    layout_path = root / "layout.json"
    snapshot_path = root / "snapshots.json"
    write_path = root / "writes.json"
    layout_path.write_text(
        json.dumps(layout or _layout_payload()), encoding="utf-8"
    )
    snapshot_path.write_text(
        json.dumps(
            snapshots
            or {
                "snapshots": [
                    {
                        "snapshot_id": "snap-a",
                        "start": 2,
                        "end": 10,
                        "read_only": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    write_path.write_text(
        json.dumps(
            writes
            or {
                "writes": [
                    {
                        "write_id": "w1",
                        "sequence": 1,
                        "logical_offset": 8,
                        "length": 2,
                        "content_hex": "ffff",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return layout_path, snapshot_path, write_path


def test_end_to_end_mapping_parity_snapshot_and_hash(tmp_path: Path) -> None:
    layout_path, snapshot_path, write_path = _write_inputs(tmp_path)
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=1,
        max_bytes_per_batch=32,
    )
    result = engine.run(
        tmp_path / "state.db",
        out_dir=tmp_path / "reports",
        include_content=True,
    )

    assert result["target_layout_version"] == 2
    assert len(result["new_layout"]["stripes"]) == 4
    assert result["new_layout"]["data_width"] == 4
    assert result["new_layout"]["stripes"][0]["empty_data_slot_count"] == 2
    assert result["batch_progress"]["all_batches_complete"] is True
    assert result["batch_progress"]["run_status"] == "complete"
    assert len(result["affected_stripes"]) == 4
    assert all(
        "width_change" in item["reasons"]
        for item in result["affected_stripes"]
    )

    assert result["hash_report"]["summary"]["inconsistent"] == 0
    assert result["hash_report"]["summary"]["missing"] == 0
    assert result["hash_report"]["summary"]["snapshot_only"] == 3
    assert (
        result["hash_report"]["summary"]["all_active_blocks_consistent"]
        is True
    )
    assert result["hash_report"]["summary"]["all_parity_relations_valid"] is True
    assert all(
        stripe["parity_relation_valid"]
        for stripe in result["new_layout"]["stripes"]
    )
    snapshot_row = result["snapshot_protection"]["snapshots"][0]
    assert snapshot_row["content_unchanged"] is True
    assert snapshot_row["before_hash"] == sha256_hex(b"01PH01WT")
    assert snapshot_row["after_hash"] == snapshot_row["before_hash"]
    assert result["snapshot_protection"]["summary"]["protected_block_count"] == 3

    analysis = engine.analyze()
    changed = next(
        block
        for block in analysis.target_layout.data_blocks()
        if block.logical_offset == 8
    )
    assert changed.stored == b"\xff\xff01"
    assert changed.copy_on_write is True
    old_block = analysis.source_by_id["s1-d0"]
    assert old_block.stored_original == b"WT01"

    ledger = result["capacity_ledger"]
    assert ledger["source_effective_data_capacity_bytes"] == 32
    assert ledger["target_effective_data_capacity_bytes"] == 64
    assert ledger["capacity_delta_bytes"] == 32
    assert ledger["migration_total_bytes"] == 48
    assert ledger["migration_total_matches_batch_plan"] is True
    assert ledger["snapshot_protected_block_count"] == 3
    assert result["accounting_checks"] == {
        "migration_total_matches_batch_plan": True,
        "migration_data_total_matches_batch_plan": True,
        "snapshot_protected_count_matches_list": True,
        "snapshot_protected_count_matches_flat_list": True,
    }
    assert (
        ledger["migration_data_total_bytes"]
        == result["migration_plan"]["summary"]["migration_data_total_bytes"]
    )
    for report_name in (
        "affected_stripes.json",
        "migration_plan.json",
        "new_layout.json",
        "hash_report.json",
        "snapshot_protection.json",
        "capacity_ledger.json",
        "recovery_report.json",
        "anomaly_ledger.json",
        "expansion_result.json",
    ):
        assert (tmp_path / "reports" / report_name).is_file()


def test_resume_and_deterministic_hash_report(tmp_path: Path) -> None:
    layout_path, snapshot_path, write_path = _write_inputs(tmp_path / "inputs")
    first_engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=1,
        max_bytes_per_batch=32,
    )
    first = first_engine.run(
        tmp_path / "resume.db",
        out_dir=tmp_path / "partial",
        max_batches=1,
    )
    assert first["batch_progress"]["completed_batch_numbers"] == [0]
    assert first["batch_progress"]["pending_batch_numbers"] == [1, 2, 3]

    resumed_engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=9,
        max_bytes_per_batch=9999,
    )
    resumed = resumed_engine.run(
        tmp_path / "resume.db",
        out_dir=tmp_path / "resumed",
    )
    assert resumed["batch_progress"]["completed_batch_numbers"] == [0, 1, 2, 3]
    assert resumed["batch_progress"]["all_batches_complete"] is True

    source = parse_inputs(layout_path, snapshot_path, write_path)
    analysis = ExpansionPlanner(
        source,
        max_stripes_per_batch=4,
        max_bytes_per_batch=9999,
    ).build()
    other_engine = ExpansionEngine(
        source,
        max_stripes_per_batch=4,
        max_bytes_per_batch=9999,
    )
    other = other_engine.run(tmp_path / "other.db", out_dir=tmp_path / "other")
    assert (
        resumed["new_layout"]["stripes"]
        == analysis.target_layout.to_dict()["stripes"]
    )
    assert resumed["hash_report"] == other["hash_report"]
    assert resumed["snapshot_protection"] == other["snapshot_protection"]
    assert (
        resumed["new_layout"]["stripes"]
        == other["new_layout"]["stripes"]
    )

    with SQLiteRepository(tmp_path / "resume.db") as repository:
        latest = repository.latest_completed_batch("pond-vol-1")
        assert latest is not None
        assert int(latest["batch_no"]) == 3
        assert int(latest["next_batch_no"]) == 4
        batches = repository.get_batches("pond-vol-1", 2)
        assert [int(batch["completed"]) for batch in batches] == [1, 1, 1, 1]


def test_single_block_recovery_and_unrecoverable_stripe(tmp_path: Path) -> None:
    recoverable_root = tmp_path / "recoverable"
    layout_path, snapshot_path, write_path = _write_inputs(
        recoverable_root,
        layout=_layout_payload(corrupt_blocks={"s0-d1"}),
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=2,
        max_bytes_per_batch=100,
        repair_recoverable=True,
    )
    result = engine.run(recoverable_root / "state.db")
    assert result["recovery"]["recoverable_stripes"]
    assert not result["recovery"]["unrecoverable_stripes"]
    recovered = result["recovery"]["recoverable_stripes"][0]
    assert recovered["matches_old_original"] is True
    assert recovered["repair_applied"] is True
    assert result["hash_report"]["summary"]["inconsistent"] == 1
    assert result["hash_report"]["summary"]["final_status_counts"]["consistent"] == 12
    assert result["hash_report"]["summary"]["all_active_blocks_consistent"] is True
    assert result["hash_report"]["summary"]["all_parity_relations_valid"] is True
    inconsistent_entry = next(
        entry
        for entry in result["hash_report"]["entries"]
        if entry["status"] == "inconsistent"
    )
    assert inconsistent_entry["final_status"] == "consistent"
    assert inconsistent_entry["recovery_status"] == "recovered"

    unrecoverable_root = tmp_path / "unrecoverable"
    layout_path, snapshot_path, write_path = _write_inputs(
        unrecoverable_root,
        layout=_layout_payload(corrupt_blocks={"s0-d0", "s0-d1"}),
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=2,
        max_bytes_per_batch=100,
    )
    result = engine.run(unrecoverable_root / "state.db")
    assert len(result["recovery"]["unrecoverable_stripes"]) == 1
    assert not result["recovery"]["recoverable_stripes"]
    assert result["hash_report"]["summary"]["inconsistent"] == 2
    assert result["hash_report"]["summary"]["all_active_blocks_consistent"] is False
    assert result["hash_report"]["summary"]["all_parity_relations_valid"] is False


def test_layout_version_conflict_rejects_stale_offsets(tmp_path: Path) -> None:
    first_root = tmp_path / "first"
    layout_path, snapshot_path, write_path = _write_inputs(
        first_root,
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=1,
        max_bytes_per_batch=32,
    )
    engine.run(first_root / "state.db", max_batches=1)

    newer_layout = _layout_payload(
        version=2,
        disk_count=5,
        added_disks=1,
    )
    newer_root = tmp_path / "newer"
    layout_path2, snapshot_path2, write_path2 = _write_inputs(
        newer_root,
        layout=newer_layout,
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    newer_engine = ExpansionEngine.from_files(
        layout_path2,
        snapshot_path2,
        write_path2,
        max_stripes_per_batch=2,
        max_bytes_per_batch=100,
    )
    newer_result = newer_engine.run(first_root / "state.db")
    assert newer_result["target_layout_version"] == 3

    stale_engine = ExpansionEngine.from_files(
        first_root / "layout.json",
        first_root / "snapshots.json",
        first_root / "writes.json",
        max_stripes_per_batch=1,
        max_bytes_per_batch=32,
    )
    with pytest.raises(VersionConflictError):
        stale_engine.run(first_root / "state.db")

    with SQLiteRepository(first_root / "state.db") as repository:
        run = repository.get_run("pond-vol-1", 2)
        assert run is not None
        assert run["status"] == "running"
        assert repository.get_batches("pond-vol-1", 2)[0]["completed"] == 1


def test_missing_block_is_reported_and_rebuilt(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    layout_path, snapshot_path, write_path = _write_inputs(
        root,
        layout=_layout_payload(missing_blocks={"s0-d1"}),
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=2,
        max_bytes_per_batch=100,
    )
    result = engine.run(root / "state.db")
    assert result["hash_report"]["summary"]["missing"] == 1
    assert result["recovery"]["recoverable_stripes"][0]["initial_status"] == "missing"
    recovered = result["recovery"]["recoverable_stripes"][0]
    assert recovered["matches_old_original"] is True
    missing_entry = next(
        entry
        for entry in result["hash_report"]["entries"]
        if entry["status"] == "missing"
    )
    assert missing_entry["final_status"] == "consistent"

    unknown_root = tmp_path / "missing-without-expected-content"
    unknown_layout = _layout_payload(missing_blocks={"s0-d1"})
    del unknown_layout["stripes"][0]["data_blocks"][1]["content_hex"]
    layout_path, snapshot_path, write_path = _write_inputs(
        unknown_root,
        layout=unknown_layout,
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=2,
        max_bytes_per_batch=100,
    )
    result = engine.run(unknown_root / "state.db")
    recovered = result["recovery"]["recoverable_stripes"][0]
    assert recovered["matches_old_original"] is True
    target = next(
        block
        for block in engine.analyze().target_layout.data_blocks()
        if block.source_block_id == "s0-d1"
    )
    assert target.stored == b"PH01"


def test_same_target_version_different_layout_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "conflict"
    layout_path, snapshot_path, write_path = _write_inputs(
        root,
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(layout_path, snapshot_path, write_path)
    engine.run(root / "state.db", max_batches=1)

    changed = _layout_payload()
    changed["stripes"][0]["data_blocks"][0]["content_hex"] = (
        b"ZZ01".hex()
    )
    changed_layout, changed_snapshot, changed_write = _write_inputs(
        root / "changed",
        layout=changed,
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    conflict_engine = ExpansionEngine.from_files(
        changed_layout, changed_snapshot, changed_write
    )
    with pytest.raises(VersionConflictError):
        conflict_engine.run(root / "state.db")


def test_sqlite_persists_queryable_batch_positions(tmp_path: Path) -> None:
    root = tmp_path / "query"
    layout_path, snapshot_path, write_path = _write_inputs(
        root,
        snapshots={"snapshots": []},
        writes={"writes": []},
    )
    engine = ExpansionEngine.from_files(
        layout_path,
        snapshot_path,
        write_path,
        max_stripes_per_batch=2,
        max_bytes_per_batch=32,
    )
    engine.run(root / "state.db", max_batches=1)

    connection = sqlite3.connect(root / "state.db")
    connection.row_factory = sqlite3.Row
    try:
        batch = connection.execute(
            """
            SELECT * FROM batch_positions
            WHERE volume_id = ? AND target_layout_version = ? AND batch_no = 0
            """,
            ("pond-vol-1", 2),
        ).fetchone()
        assert batch is not None
        assert batch["completed"] == 1
        assert json.loads(batch["migrated_stripe_ids_json"]) == [0, 1]
        assert batch["parity_recomputed"] == 1
        assert batch["next_stripe_index"] == 2
        assert batch["next_batch_no"] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM block_hashes"
        ).fetchone()[0] > 0
        assert connection.execute(
            "SELECT COUNT(*) FROM snapshot_protections"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM capacity_ledgers"
        ).fetchone()[0] == 1
    finally:
        connection.close()

