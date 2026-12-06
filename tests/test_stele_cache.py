from __future__ import annotations

import json
from pathlib import Path

import pytest

from stele_cache.config import DEFAULT_CONFIG, deep_merge, normalize_config
from stele_cache.dataset import Dataset, load_dataset, validate_dataset
from stele_cache.errors import ShardReferenceError
from stele_cache.generator import HOT_ZONE, LONG_TAIL, generate_dataset
from stele_cache.link import estimate_fetch_latency_ms
from stele_cache.pipeline import run_pipeline, simulate_dataset, write_validation_failure
from stele_cache.scoring import WindowLedger
from stele_cache.snapshot import build_snapshot_diff
from stele_cache.verify import verify_dataset_output


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def minimal_config(**overrides: object) -> dict:
    return normalize_config(deep_merge(DEFAULT_CONFIG, overrides))


def make_dataset(
    tmp_path: Path,
    shards: list[dict],
    requests: list[dict],
    config: dict | None = None,
    links: list[dict] | None = None,
) -> Dataset:
    root = tmp_path / "dataset"
    root.mkdir(parents=True, exist_ok=True)
    config = config or minimal_config()
    manifest_rows: list[dict] = []
    for shard in shards:
        manifest_row = dict(shard)
        manifest_row.setdefault("stele_id", "STL-TEST")
        manifest_row.setdefault("category", "main_detail")
        manifest_row.setdefault("version", 1)
        manifest_row.setdefault("digest", f"digest-{shard['shard_id']}")
        manifest_row.setdefault("cacheable", True)
        manifest_rows.append(manifest_row)
    manifest = {"schema_version": 1, "shards": manifest_rows}
    metadata = {
        "schema_version": 1,
        "shards": [
            {
                "shard_id": row["shard_id"],
                "stele_id": row["stele_id"],
                "category": row["category"],
                "version": row["version"],
                "length_bytes": row["length_bytes"],
                "digest": row["digest"],
                "cacheable": row["cacheable"],
            }
            for row in manifest_rows
        ],
    }
    write_json(root / "cache_config.json", config)
    write_json(root / "shard_manifest.json", manifest)
    write_json(root / "shard_metadata.json", metadata)
    (root / "requests.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in requests), encoding="utf-8"
    )
    link_rows = links or [
        {"sample_id": "L0000", "logical_time_ms": 0, "bandwidth_bps": 10_000_000, "rtt_ms": 10}
    ]
    (root / "link_samples.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in link_rows), encoding="utf-8"
    )
    return load_dataset(root)


def test_window_boundary_uses_logical_time_half_open_rule() -> None:
    events = [
        {"seq": 0, "logical_time_ms": 0, "shard_id": "A", "estimated_cost_ms": 1.0, "is_miss": True},
        {"seq": 1, "logical_time_ms": 1000, "shard_id": "A", "estimated_cost_ms": 1.0, "is_miss": True},
        {"seq": 2, "logical_time_ms": 2000, "shard_id": "A", "estimated_cost_ms": 1.0, "is_miss": True},
    ]

    excluded = WindowLedger(1000, "exclude_start")
    excluded.events = list(events)
    removed = excluded.prune(2000)
    assert [event["seq"] for event in excluded.events] == [2]
    assert {event["seq"] for event in removed} == {0, 1}

    included = WindowLedger(1000, "include_start")
    included.events = list(events)
    included.prune(2000)
    assert [event["seq"] for event in included.events] == [1, 2]


def test_latency_conversion_uses_bytes_bandwidth_and_rtt() -> None:
    latency_ms = estimate_fetch_latency_ms(1_000_000, 10_000_000, 20)
    assert pytest.approx(float(latency_ms), rel=1e-12) == 820.0


def test_validation_reports_e_shard_ref_and_conflict_ids(tmp_path: Path) -> None:
    dataset = make_dataset(
        tmp_path,
        shards=[
            {"shard_id": "SHARD-A", "length_bytes": 100, "digest": "same"},
        ],
        requests=[
            {"seq": 0, "logical_time_ms": 0, "shard_id": "SHARD-A"},
            {"seq": 1, "logical_time_ms": 1000, "shard_id": "SHARD-MISSING"},
        ],
    )
    metadata_path = dataset.root / "shard_metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["shards"][0]["length_bytes"] = 101
    write_json(metadata_path, metadata)

    dataset = load_dataset(dataset.root)
    with pytest.raises(ShardReferenceError) as exc_info:
        validate_dataset(dataset)
    error = exc_info.value
    assert error.business_code == "E_SHARD_REF"
    assert set(error.conflict_shard_ids()) == {"SHARD-A", "SHARD-MISSING"}

    report = write_validation_failure(tmp_path / "out", error)
    assert report["business_code"] == "E_SHARD_REF"
    persisted = json.loads((tmp_path / "out" / "validation_report.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "failed"
    assert "SHARD-MISSING" in persisted["conflict_shard_ids"]


def test_non_cacheable_shard_is_p0_and_never_resident(tmp_path: Path) -> None:
    config = minimal_config(prefetch={"enabled": False, "lookahead_requests": 1, "same_stele_only": True, "max_shards_per_request": 1})
    dataset = make_dataset(
        tmp_path,
        shards=[
            {"shard_id": "CACHE-A", "length_bytes": 100},
            {"shard_id": "LOCK-B", "length_bytes": 100, "cacheable": False, "category": "restricted_seal"},
        ],
        requests=[
            {"seq": 0, "logical_time_ms": 0, "shard_id": "CACHE-A"},
            {"seq": 1, "logical_time_ms": 1000, "shard_id": "LOCK-B"},
            {"seq": 2, "logical_time_ms": 2000, "shard_id": "LOCK-B"},
        ],
        config=config,
    )
    result = simulate_dataset(dataset, validate_dataset(dataset))
    lock_decisions = [decision for decision in result.decisions if decision["shard_id"] == "LOCK-B"]
    assert [decision["decision"] for decision in lock_decisions] == ["miss", "miss"]
    assert all(decision["admitted_to_cache"] is False for decision in lock_decisions)
    assert "LOCK-B" not in result.capacity_budget["resident_shard_ids"]
    lock_ownership = next(row for row in result.ownership if row["shard_id"] == "LOCK-B")
    assert lock_ownership["resident"] is False
    assert lock_ownership["priority_tier"] == "P0_NON_RESIDENT"
    assert lock_ownership["priority_score"] == 0.0
    assert result.evictions == []


def test_priority_lru_eviction_order_and_budget_identity(tmp_path: Path) -> None:
    config = minimal_config(
        cache_capacity_bytes=200,
        window_ms=100_000,
        scoring={
            "heat_weight": 0.6,
            "cost_weight": 0.4,
            "heat_saturation_requests": 100,
            "cost_saturation_latency_ms": 100_000,
            "tiers": DEFAULT_CONFIG["scoring"]["tiers"],
        },
        prefetch={"enabled": False, "lookahead_requests": 1, "same_stele_only": True, "max_shards_per_request": 1},
    )
    dataset = make_dataset(
        tmp_path,
        shards=[
            {"shard_id": "SHARD-A", "length_bytes": 100},
            {"shard_id": "SHARD-B", "length_bytes": 100},
            {"shard_id": "SHARD-C", "length_bytes": 100},
        ],
        requests=[
            {"seq": 0, "logical_time_ms": 0, "shard_id": "SHARD-A"},
            {"seq": 1, "logical_time_ms": 1000, "shard_id": "SHARD-B"},
            {"seq": 2, "logical_time_ms": 2000, "shard_id": "SHARD-C"},
            {"seq": 3, "logical_time_ms": 3000, "shard_id": "SHARD-A"},
        ],
        config=config,
        links=[{"sample_id": "L0", "logical_time_ms": 0, "bandwidth_bps": 1_000_000_000, "rtt_ms": 10}],
    )
    result = simulate_dataset(dataset, validate_dataset(dataset))
    assert [record["evicted_shard_id"] for record in result.evictions] == ["SHARD-A", "SHARD-B"]
    assert result.capacity_budget["resident_shard_ids"] == ["SHARD-A", "SHARD-C"]
    assert result.capacity_budget["resident_bytes"] == 200
    assert result.capacity_budget["free_bytes"] == 0
    assert result.capacity_budget["budget_identity_ok"] == 1
    assert result.decisions[3]["decision"] == "miss"


def test_prefetch_does_not_change_current_decision_and_warms_next(tmp_path: Path) -> None:
    config = minimal_config(cache_capacity_bytes=10_000)
    dataset = make_dataset(
        tmp_path,
        shards=[
            {"shard_id": "PAGE-01", "stele_id": "STL-PAGE", "length_bytes": 100},
            {"shard_id": "PAGE-02", "stele_id": "STL-PAGE", "length_bytes": 100},
        ],
        requests=[
            {"seq": 0, "logical_time_ms": 0, "shard_id": "PAGE-01"},
            {"seq": 1, "logical_time_ms": 1000, "shard_id": "PAGE-02"},
        ],
        config=config,
    )
    result = simulate_dataset(dataset, validate_dataset(dataset))
    assert result.decisions[0]["decision"] == "miss"
    assert result.decisions[0]["prefetch_shards"] == ["PAGE-02"]
    assert result.decisions[1]["decision"] == "hit"
    assert result.decisions[1]["hit_cache_key"] == result.views["PAGE-02"].cache_key
    assert result.decisions[1]["hit_origin"] == "prefetch"
    category_report = next(row for row in result.accounts["by_category"] if row["category"] == "main_detail")
    assert category_report["request_count"] == 2
    assert category_report["hit_count"] == 1
    assert category_report["hit_rate"] == 0.5
    assert category_report["below_threshold"] is True
    stele_report = next(row for row in result.accounts["by_stele"] if row["stele_id"] == "STL-PAGE")
    assert stele_report["request_count"] == 2
    assert stele_report["hit_count"] == 1
    low_category = next(row for row in result.accounts["low_hit_rate_categories"] if row["category"] == "main_detail")
    assert low_category["high_frequency_source_shards"][0]["shard_id"] == "PAGE-01"


def test_snapshot_diff_distinguishes_added_overwritten_and_unchanged() -> None:
    previous = {
        "snapshot_format_version": 1,
        "snapshot_revision": "old-rev",
        "records": [
            {"record_type": "request_decision", "record_id": "request:0", "record": {"decision": "miss"}},
            {"record_type": "cache_ownership", "record_id": "ownership:A", "record": {"resident": True}},
        ],
    }
    current = {
        "snapshot_format_version": 1,
        "snapshot_revision": "new-rev",
        "records": [
            {"record_type": "request_decision", "record_id": "request:0", "record": {"decision": "hit"}},
            {"record_type": "request_decision", "record_id": "request:1", "record": {"decision": "miss"}},
            {"record_type": "cache_ownership", "record_id": "ownership:A", "record": {"resident": True}},
            {"record_type": "cache_ownership", "record_id": "ownership:B", "record": {"resident": False}},
        ],
    }
    diff = build_snapshot_diff(previous, current)
    summary = diff["summary"]
    assert summary["added_record_count"] == 2
    assert summary["overwritten_record_count"] == 1
    assert summary["removed_record_count"] == 0
    assert summary["unchanged_record_count"] == 1
    assert diff["overwritten_records"][0]["record_id"] == "request:0"
    assert {record["record_id"] for record in diff["added_records"]} == {"request:1", "ownership:B"}


@pytest.mark.parametrize("profile", [HOT_ZONE, LONG_TAIL])
def test_generated_sample_truth_and_output_verification(tmp_path: Path, profile: str) -> None:
    generated = generate_dataset(tmp_path / "samples" / profile, profile=profile, seed=20261207)
    output = tmp_path / "outputs" / profile
    result, _ = run_pipeline(generated.output_dir, output)
    report = verify_dataset_output(generated.output_dir, output, replay_check=False)
    assert report["status"] == "passed", report["mismatches"][:3]
    assert result.accounts["summary"]["hit_rate"] == generated.truth["expected_hit_rate"]


def test_hot_profile_hit_rate_is_higher_than_long_tail(tmp_path: Path) -> None:
    hot = generate_dataset(tmp_path / "hot", profile=HOT_ZONE, seed=20261207)
    long_tail = generate_dataset(tmp_path / "long", profile=LONG_TAIL, seed=20261207)
    assert hot.hit_rate > long_tail.hit_rate
    assert hot.hit_rate > 0.70
    assert long_tail.hit_rate < 0.35
