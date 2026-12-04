from __future__ import annotations

import copy
import unittest
from collections import Counter

from wind_archive.baseline import build_reference
from wind_archive.generator import GenerateConfig, generate_archive
from wind_archive.io_utils import canonical_json
from wind_archive.model import IndexKey
from wind_archive.query_engine import run_query
from wind_archive.verification import verify_query
from wind_archive.versioning import Candidate, resolve_group


def generated_fixture(
    *,
    seed: int = 20261205,
    versions: int = 3,
    tombstone_ratio: float = 0.3,
    shards: int = 4,
    unavailable: tuple[str, ...] = (),
):
    config = GenerateConfig(
        seed=seed,
        blade_start=1,
        blade_end=5,
        point_start="P01",
        point_end="P04",
        time_start="2026-01-01T00:00:00Z",
        time_end="2026-01-03T00:00:00Z",
        versions=versions,
        tombstone_ratio=tombstone_ratio,
        shard_count=shards,
        unavailable_shards=unavailable,
        unavailable_status="timeout",
        unavailable_reason="simulated timeout",
    )
    return generate_archive(config)


def candidate(
    *,
    shard: str,
    priority: int,
    logical_time: int,
    vector: dict[str, int],
    tombstone: bool = False,
    sequence: int = 0,
) -> Candidate:
    key = IndexKey(7, "P02", "2026-01-01T00:00:00Z")
    record = {
        "blade_id": key.blade_id,
        "point": key.point,
        "collected_at": key.collected_at,
        "load_value": None if tombstone else float(logical_time),
        "version_vector": vector,
        "tombstone": tombstone,
        "logical_time": logical_time,
    }
    return Candidate(
        source_shard=shard,
        shard_priority=priority,
        key=key,
        record=record,
        sequence=sequence,
    )


class GeneratorTests(unittest.TestCase):
    def test_generation_is_byte_deterministic(self) -> None:
        first_image, first_query = generated_fixture()
        second_image, second_query = generated_fixture()
        self.assertEqual(canonical_json(first_image), canonical_json(second_image))
        self.assertEqual(canonical_json(first_query), canonical_json(second_query))

    def test_every_shard_keeps_index_key_order(self) -> None:
        image, _query = generated_fixture()
        for shard in image["shards"]:
            keys = [
                IndexKey.from_record(record) for record in shard["records"]
            ]
            self.assertEqual(keys, sorted(keys), shard["shard_id"])


class ResolutionTests(unittest.TestCase):
    def test_concurrent_conflict_uses_priority_then_later_logical_time(self) -> None:
        priority_winner = resolve_group(
            [
                candidate(
                    shard="shard-a",
                    priority=0,
                    logical_time=10,
                    vector={"writer-a": 1},
                ),
                candidate(
                    shard="shard-b",
                    priority=1,
                    logical_time=20,
                    vector={"writer-b": 1},
                ),
            ]
        )
        self.assertEqual(priority_winner["basis"], "concurrent_conflict_shard_priority_and_logical_time")
        self.assertEqual(priority_winner["winner"].source_shard, "shard-a")

        logical_winner = resolve_group(
            [
                candidate(
                    shard="shard-a",
                    priority=0,
                    logical_time=10,
                    vector={"writer-a": 1},
                ),
                candidate(
                    shard="shard-b",
                    priority=0,
                    logical_time=20,
                    vector={"writer-b": 1},
                ),
            ]
        )
        self.assertEqual(logical_winner["winner"].source_shard, "shard-b")
        self.assertEqual(
            logical_winner["eliminated"][0]["reason"],
            "concurrent_conflict_lost",
        )

    def test_newer_live_version_makes_tombstone_ineffective(self) -> None:
        result = resolve_group(
            [
                candidate(
                    shard="shard-a",
                    priority=0,
                    logical_time=10,
                    vector={"writer": 1},
                    tombstone=True,
                ),
                candidate(
                    shard="shard-b",
                    priority=1,
                    logical_time=20,
                    vector={"writer": 2},
                ),
            ]
        )
        self.assertEqual(result["outcome"], "visible")
        self.assertEqual(result["winner"].source_shard, "shard-b")
        self.assertTrue(
            result["tombstones"][0]["conclusion"].startswith("tombstone ineffective:")
        )
        self.assertEqual(
            result["eliminated"][0]["reason"],
            "tombstone_ineffective_superseded_by_newer_live_version",
        )

    def test_dominating_tombstone_filters_key(self) -> None:
        result = resolve_group(
            [
                candidate(
                    shard="shard-a",
                    priority=0,
                    logical_time=10,
                    vector={"writer": 1},
                ),
                candidate(
                    shard="shard-b",
                    priority=1,
                    logical_time=20,
                    vector={"writer": 2},
                    tombstone=True,
                ),
            ]
        )
        self.assertEqual(result["outcome"], "tombstone_filtered")
        self.assertEqual(result["winner"].source_shard, "shard-b")
        self.assertTrue(result["tombstones"][0]["effective"])
        self.assertEqual(
            result["eliminated"][0]["reason"],
            "superseded_by_tombstone_successor",
        )


class QueryTests(unittest.TestCase):
    def test_fixed_seed_has_all_required_branches_and_conserves(self) -> None:
        image, query = generated_fixture()
        result = run_query(image, query)
        verification = verify_query(image, query)
        self.assertTrue(verification["passed"], verification["summary"])

        bases = Counter(
            item["basis"] for item in result["version_resolutions"]
        )
        self.assertIn("version_vector_successor", bases)
        self.assertIn("concurrent_conflict_shard_priority_and_logical_time", bases)

        tombstone_effectiveness = {
            item["effective"] for item in result["tombstone_resolutions"]
        }
        self.assertIn(True, tombstone_effectiveness)
        self.assertIn(False, tombstone_effectiveness)

        filtered_keys = {
            (
                item["index_key"]["blade_id"],
                item["index_key"]["point"],
                item["index_key"]["collected_at"],
            )
            for item in result["tombstone_filters"]
        }
        result_keys = [
            (
                item["index_key"]["blade_id"],
                item["index_key"]["point"],
                item["index_key"]["collected_at"],
            )
            for item in result["results"]
        ]
        self.assertEqual(len(result_keys), len(set(result_keys)))
        self.assertFalse(set(result_keys) & filtered_keys)
        self.assertTrue(result["accounting"]["conserved"])

    def test_cross_shard_duplicate_candidates_report_their_sources(self) -> None:
        image, query = generated_fixture()
        result = run_query(image, query)
        multi_shard_resolution = next(
            item
            for item in result["version_resolutions"]
            if len(
                {
                    candidate["source_shard"]
                    for candidate in [item["winner"]] + item["eliminated"]
                }
            )
            > 1
        )
        sources = {
            multi_shard_resolution["winner"]["source_shard"]
        } | {
            item["source_shard"] for item in multi_shard_resolution["eliminated"]
        }
        self.assertGreater(len(sources), 1)

    def test_query_filters_blade_time_and_point_but_baseline_agrees(self) -> None:
        image, query = generated_fixture()
        narrowed = copy.deepcopy(query)
        narrowed["blade_id_range"] = {"start": 2, "end": 4}
        narrowed["time_range"] = {
            "start": "2026-01-01T06:00:00Z",
            "end": "2026-01-02T12:00:00Z",
        }
        narrowed["points"] = ["P02", "P04"]
        result = run_query(image, narrowed)
        reference = build_reference(image, narrowed)

        for row in result["results"]:
            self.assertTrue(2 <= row["index_key"]["blade_id"] <= 4)
            self.assertIn(row["index_key"]["point"], {"P02", "P04"})
            self.assertTrue(
                "2026-01-01T06:00:00Z"
                <= row["index_key"]["collected_at"]
                <= "2026-01-02T12:00:00Z"
            )
        self.assertEqual(result["results"], reference["results"])
        self.assertEqual(result["merged_keys"], reference["merged_keys"])
        self.assertTrue(result["accounting"]["conserved"])

    def test_missing_shard_forces_partial_result_and_null_ledger(self) -> None:
        image, query = generated_fixture()
        with_timeout = copy.deepcopy(query)
        with_timeout["unavailable_shards"] = [
            {
                "shard_id": "shard-02",
                "status": "timeout",
                "reason": "simulated timeout",
            }
        ]
        result = run_query(image, with_timeout)
        self.assertTrue(result["partial"])
        self.assertEqual(
            [item["shard_id"] for item in result["missing_shards"]],
            ["shard-02"],
        )
        missing_ledger = next(
            item
            for item in result["shard_contributions"]
            if item["shard_id"] == "shard-02"
        )
        self.assertEqual(missing_ledger["status"], "unavailable")
        self.assertIsNone(missing_ledger["candidate_rows"])
        self.assertIsNone(missing_ledger["result_rows"])
        self.assertTrue(result["accounting"]["conserved"])

        missing = result["missing_shards"][0]
        self.assertEqual(
            missing["hash_partition"],
            next(
                shard["hash_partition"]
                for shard in image["shards"]
                if shard["shard_id"] == "shard-02"
            ),
        )
        self.assertTrue(missing["affected_query_keys"]["key_ranges"])


if __name__ == "__main__":
    unittest.main()

