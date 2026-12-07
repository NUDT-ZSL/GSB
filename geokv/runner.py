"""End-to-end deterministic pipeline and report generation."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .core import (
    DocumentStore,
    StoreConfig,
    recover_store,
    restart_store,
)
from .generator import (
    DEFAULT_RECORD_COUNT,
    DEFAULT_SEED,
    generate_scenario,
)
from .model import canonical_json_bytes, parse_stream
from .verification import (
    compare_recovered_with_reference,
    independent_reference_replay,
    verify_segment_digests,
)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _automatic_crash_sequence(valid_writes: list[Any], threshold: int) -> int:
    if not valid_writes:
        raise ValueError("cannot choose a crash point for an empty valid stream")
    count = len(valid_writes)
    if count <= 1:
        return valid_writes[0].write_seq
    max_boundary = ((count - 1) // threshold) * threshold
    if max_boundary <= 0:
        return valid_writes[count // 2].write_seq
    target = max(threshold, int(round(count * 0.58 / threshold)) * threshold)
    boundary = min(max_boundary, target)
    return valid_writes[boundary - 1].write_seq


def _copy_full_store_for_restart(
    source: Path,
    target: Path,
    *,
    repair_demo: bool,
    repair_demo_segment: int | None,
    state_filename: str,
) -> int | None:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    if not repair_demo:
        return None

    state_path = target / state_filename
    state = json.loads(state_path.read_text(encoding="utf-8"))
    segments = state.get("segments", [])
    if not segments:
        return None
    segment_ids = [int(value["segment_id"]) for value in segments]
    chosen = (
        repair_demo_segment
        if repair_demo_segment is not None
        else segment_ids[0]
    )
    found = False
    for value in segments:
        if int(value["segment_id"]) == chosen:
            value["digest"] = "sha256:" + "0" * 64
            found = True
            break
    if not found:
        raise ValueError(
            f"repair demo segment {chosen} is not present in the full store"
        )
    state["demonstration_note"] = (
        "state manifest digest intentionally altered before restart"
    )
    state_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return chosen


def run_pipeline(
    *,
    output_dir: str | Path = "sample_output",
    data_dir: str | Path = "store_data",
    seed: int = DEFAULT_SEED,
    record_count: int = DEFAULT_RECORD_COUNT,
    flush_threshold: int = 4,
    segment_size_limit: int = 900,
    crash_seq: int | None = None,
    repair_demo: bool = True,
    repair_demo_segment: int | None = None,
    state_filename: str = "state.json",
) -> dict[str, Any]:
    """Run all storage phases on one fixed generated input."""

    output_path = Path(output_dir)
    data_path = Path(data_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    data_path.mkdir(parents=True, exist_ok=True)
    config = StoreConfig(
        flush_threshold=flush_threshold,
        segment_size_limit=segment_size_limit,
        state_filename=state_filename,
    )

    scenario = generate_scenario(seed=seed, record_count=record_count)
    parsed = parse_stream(scenario["records"])
    valid_writes = parsed["valid_writes"]
    if not valid_writes:
        raise ValueError("generated stream has no valid writes")

    if crash_seq is None:
        crash_seq = _automatic_crash_sequence(valid_writes, flush_threshold)
    if not isinstance(crash_seq, int) or isinstance(crash_seq, bool):
        raise ValueError("crash_seq must be an integer")

    reference = independent_reference_replay(
        write.clone() for write in valid_writes
    )

    full_dir = data_path / "full"
    full_store = DocumentStore.create(
        full_dir, config=config, reset=True
    )
    full_write_decisions = [
        full_store.write(write.clone(), origin="write")
        for write in valid_writes
    ]
    if full_store.pending:
        full_store.flush(reason="final_partial_batch")
    full_store.save_state()
    full_progress = full_store.progress_snapshot()
    full_manifest = full_store.manifest_dict()
    full_resolution = full_store.version_resolution_report()
    full_digest_check = verify_segment_digests(
        full_store, data_dir=full_dir
    )

    crash_dir = data_path / "crash"
    crash_store = DocumentStore.create(
        crash_dir, config=config, reset=True
    )
    crash_decisions = [
        crash_store.write(write.clone(), origin="write")
        for write in valid_writes
        if write.write_seq <= crash_seq
    ]
    if crash_store.pending:
        crash_store.flush(reason="pre_crash_checkpoint")
    crash_store.save_state()
    crash_pre_progress = crash_store.progress_snapshot()
    crash_state = crash_store.state_dict()
    crash_visible_before = crash_store.visible_documents()
    crash_state_unflushed_keys = list(crash_state["unflushed_keys"])

    replay_writes = [
        write.clone() for write in valid_writes if write.write_seq > crash_seq
    ]
    recovered_store, recovery = recover_store(
        crash_dir,
        config,
        crash_write_seq=crash_seq,
        replay_writes=replay_writes,
    )
    recovered_visible = recovered_store.visible_documents()
    comparison = compare_recovered_with_reference(
        recovered_visible, reference["baseline"]
    )
    recovered_manifest = recovered_store.manifest_dict()
    recovered_resolution = recovered_store.version_resolution_report()
    recovered_digest_check = verify_segment_digests(
        recovered_store, data_dir=crash_dir
    )

    restart_dir = data_path / "restart_demo"
    corrupted_segment_id = _copy_full_store_for_restart(
        full_dir,
        restart_dir,
        repair_demo=repair_demo,
        repair_demo_segment=repair_demo_segment,
        state_filename=state_filename,
    )
    restarted_store, restart_report = restart_store(restart_dir, config)
    restart_report["intentionally_altered_state_segment_id"] = (
        corrupted_segment_id
    )
    restart_report["state_file_after_repair"] = str(restart_dir / state_filename)
    restart_report["repaired_manifest"] = restarted_store.manifest_dict()
    repair_demo_was_recomputed = (
        corrupted_segment_id is None
        or corrupted_segment_id
        in restart_report["recomputed_segment_ids"]
    )
    state_restart_pass = (
        restart_report["state_version_after_repair"] == 1
        and restart_report["repaired_manifest"]["all_document_digests_match"]
        and repair_demo_was_recomputed
        and not restart_report["rescan_errors"]
    )

    result = {
        "scenario_stream": {
            "generator": scenario["generator"],
            "seed": scenario["seed"],
            "record_count": scenario["record_count"],
            "records": scenario["records"],
            "scenario_tags": scenario["scenario_tags"],
            "points": scenario["points"],
            "crash_write_seq": crash_seq,
            "true_visible_version_baseline": reference["baseline"],
            "valid_write_count": parsed["valid_count"],
            "structural_error_count": parsed["error_count"],
        },
        "normalized_documents": {
            "count": parsed["valid_count"],
            "documents": parsed["normalized_documents"],
        },
        "structural_errors": {
            "count": parsed["error_count"],
            "errors": parsed["errors"],
        },
        "flush_report": {
            "flush_threshold": flush_threshold,
            "segment_size_limit": segment_size_limit,
            "events": full_store.flush_events,
            "final_persisted_progress": full_progress,
            "unflushed_keys_after_final_flush": sorted(full_store.pending_keys),
        },
        "segment_manifest": full_manifest,
        "version_resolution": full_resolution,
        "crash_recovery": {
            "crash_write_seq": crash_seq,
            "pre_crash": {
                "progress": crash_pre_progress,
                "segment_ids": [segment.segment_id for segment in crash_store.segments],
                "visible_documents": crash_visible_before,
                "state_unflushed_keys": crash_state_unflushed_keys,
                "write_decisions": crash_decisions,
                "flush_events": crash_store.flush_events,
            },
            "replay_candidate_write_sequences": [
                write.write_seq for write in replay_writes
            ],
            **recovery,
            "recovered_visible_documents": recovered_visible,
            "recovered_version_resolution": recovered_resolution,
            "recovered_segment_manifest": recovered_manifest,
        },
        "verification": {
            "reference_replay": reference,
            "recovered_vs_reference": comparison,
            "full_store_segment_digest_check": full_digest_check,
            "recovered_store_segment_digest_check": recovered_digest_check,
            "full_store_resolution": full_resolution,
            "full_store_visible_documents": full_store.visible_documents(),
            "all_checks_pass": (
                comparison["matches"]
                and full_digest_check["all_record_content_digests_match"]
                and full_digest_check["all_segment_file_digests_match"]
                and full_digest_check["unique_visible_version_per_key"]
                and recovered_digest_check["all_record_content_digests_match"]
                and recovered_digest_check["all_segment_file_digests_match"]
                and recovered_digest_check["unique_visible_version_per_key"]
                and not recovery["segment_scan_errors"]
            ),
        },
        "restart_state_check": restart_report,
        "summary": {
            "seed": seed,
            "record_count": record_count,
            "flush_threshold": flush_threshold,
            "segment_size_limit": segment_size_limit,
            "crash_write_seq": crash_seq,
            "input_records": parsed["input_count"],
            "valid_writes": parsed["valid_count"],
            "structural_errors": parsed["error_count"],
            "full_store_progress": full_progress,
            "full_store_visible_documents": full_manifest["visible_documents"].__len__(),
            "version_conflicts": len(
                full_resolution["version_digest_conflicts"]
            ),
            "overwritten_versions": len(
                full_resolution["overwritten_versions"]
            ),
            "duplicate_reports": len(full_resolution["duplicate_reports"]),
            "crash_rebuilt_actions": recovery["recovered_action_summary"][
                "segment_rebuild_actions"
            ],
            "crash_replay_actions": recovery["recovered_action_summary"][
                "replay_actions"
            ],
            "recovered_matches_reference": comparison["matches"],
            "different_keys": comparison["different_keys"],
            "first_difference": comparison["first_difference"],
            "segment_digests_match": (
                full_digest_check["all_record_content_digests_match"]
                and full_digest_check["all_segment_file_digests_match"]
                and recovered_digest_check["all_record_content_digests_match"]
                and recovered_digest_check["all_segment_file_digests_match"]
            ),
            "unique_visible_version_per_key": (
                full_digest_check["unique_visible_version_per_key"]
                and recovered_digest_check["unique_visible_version_per_key"]
            ),
            "state_version_before_repair": restart_report[
                "state_version_before_repair"
            ],
            "state_version_after_repair": restart_report[
                "state_version_after_repair"
            ],
            "state_restart_pass": state_restart_pass,
            "recomputed_segment_ids": restart_report[
                "recomputed_segment_ids"
            ],
            "acceptance_pass": None,
        },
    }
    result["summary"]["acceptance_pass"] = (
        result["verification"]["all_checks_pass"]
        and result["summary"]["segment_digests_match"]
        and result["summary"]["unique_visible_version_per_key"]
        and result["summary"]["state_restart_pass"]
    )

    _write_json(output_path / "scenario_stream.json", result["scenario_stream"])
    _write_json(
        output_path / "normalized_documents.json", result["normalized_documents"]
    )
    _write_json(output_path / "structural_errors.json", result["structural_errors"])
    _write_json(output_path / "flush_report.json", result["flush_report"])
    _write_json(output_path / "segment_manifest.json", result["segment_manifest"])
    _write_json(
        output_path / "version_resolution.json", result["version_resolution"]
    )
    _write_json(output_path / "crash_recovery.json", result["crash_recovery"])
    _write_json(output_path / "verification.json", result["verification"])
    _write_json(
        output_path / "restart_state_check.json", result["restart_state_check"]
    )
    _write_json(output_path / "summary.json", result["summary"])
    _write_json(output_path / "full_store_state_snapshot.json", full_store.state_dict())
    _write_json(
        output_path / "recovered_store_state_snapshot.json",
        recovered_store.state_dict(),
    )
    return result
