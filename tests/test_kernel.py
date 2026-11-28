"""内核端到端与单元测试，全部基于 Python 标准库 unittest。

运行：python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kernel.benchmark import build_layout, run_benchmark
from kernel.codecs import decode, encode
from kernel.config import layout_fingerprint, load_config
from kernel.errors import (
    AllBlocksExcluded,
    KernelError,
    ERR_ALL_BLOCKS_EXCLUDED,
    ERR_INDEX_CORRUPT,
    ERR_INVALID_PARAM,
    ERR_MANIFEST_CORRUPT,
    ERR_STORE_FINGERPRINT_MISMATCH,
    ERR_UNKNOWN_COLUMN,
    ERR_UNSUPPORTED_OP,
)
from kernel.generator import generate_queries, generate_records
from kernel.model import COLUMN_ORDER
from kernel.query import (
    execute_indexed_query,
    full_scan_baseline,
    validate_predicates,
)
from kernel.skipindex import build_skip_index, entry_checksum, verify_index_against_blocks
from kernel.stats import compute_column_stat
from kernel.store import load_store, save_store
from kernel.tablet import partition_records

ROOT = Path(__file__).resolve().parents[1]


class CodecRoundTripTest(unittest.TestCase):
    def test_all_codecs_roundtrip_with_nulls_and_negatives(self) -> None:
        values = [None, 3, -7, 3, 100000, -1, None, 255, 0]
        nulls = [value is None for value in values]
        for codec in ("raw", "bitpack", "dict", "rle"):
            blob = encode(codec, values, nulls)
            self.assertEqual(decode(blob, len(values)), values, codec)

    def test_all_null_column(self) -> None:
        values = [None, None, None]
        nulls = [True, True, True]
        for codec in ("raw", "bitpack", "dict", "rle"):
            blob = encode(codec, values, nulls)
            self.assertEqual(decode(blob, 3), values)

    def test_bitpack_signed_width(self) -> None:
        values = [-16, -1, 0, 15]
        blob = encode("bitpack", values, [False] * 4)
        self.assertEqual(decode(blob, 4), values)


class GeneratorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(ROOT / "config.json")

    def test_deterministic_and_field_bounds(self) -> None:
        first = generate_records(self.cfg)
        second = generate_records(self.cfg)
        self.assertEqual(first, second)
        self.assertEqual(len(first), self.cfg["generator"]["total_records"])
        self.assertEqual(len({row["txn_id"] for row in first}), len(first))
        merchants = set(self.cfg["generator"]["schema"]["merchant_id"]["values"])
        statuses = set(self.cfg["generator"]["schema"]["status_code"]["values"])
        amount_spec = self.cfg["generator"]["schema"]["amount_cent"]
        term_spec = self.cfg["generator"]["schema"]["terminal_id"]
        for row in first:
            self.assertIn(row["merchant_id"], merchants)
            self.assertIn(row["status_code"], statuses)
            self.assertTrue(amount_spec["min"] <= row["amount_cent"] <= amount_spec["max"])
            self.assertTrue(
                row["terminal_id"] is None
                or term_spec["min"] <= row["terminal_id"] <= term_spec["max"]
            )

    def test_null_injection_present(self) -> None:
        records = generate_records(self.cfg)
        null_count = sum(1 for row in records if row["terminal_id"] is None)
        self.assertGreater(null_count, 0)


class TabletTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(ROOT / "config.json")
        self.records = generate_records(self.cfg)
        self.blocks = partition_records(self.records, self.cfg)

    def test_blocks_cover_all_rows_with_tail_marker(self) -> None:
        covered = sum(block.row_count for block in self.blocks)
        self.assertEqual(covered, len(self.records))
        self.assertTrue(any(block.is_tail for block in self.blocks))
        block_size = self.cfg["partitioning"]["block_row_count"]
        for block in self.blocks:
            self.assertLessEqual(block.row_count, block_size)
            self.assertEqual(block.is_tail, block.row_count < block_size)
            self.assertEqual(block.row_end - block.row_start, block.row_count)
            for column in COLUMN_ORDER:
                self.assertEqual(
                    block.null_count_by_column[column],
                    sum(block.null_masks[column]),
                )

    def test_row_checksum_stable(self) -> None:
        rebuilt = partition_records(generate_records(self.cfg), self.cfg)
        self.assertEqual(
            [block.row_checksum for block in self.blocks],
            [block.row_checksum for block in rebuilt],
        )


class IndexAndQueryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(ROOT / "config.json")
        self.records = generate_records(self.cfg)
        self.blocks = partition_records(self.records, self.cfg)
        self.layout = build_layout(
            self.blocks, self.cfg, "balanced", self.cfg["skip_index"]["granularity"]
        )

    def test_granularity_changes_entry_count(self) -> None:
        g1 = build_skip_index(self.blocks, self.cfg, 1)
        g4 = build_skip_index(self.blocks, self.cfg, 4)
        self.assertEqual(len(g1), len(self.blocks))
        self.assertLess(len(g4), len(g1))

    def test_every_valid_query_matches_baseline(self) -> None:
        queries = generate_queries(self.cfg, self.records)["valid"]
        for query in queries:
            predicates = validate_predicates(query["predicates"], self.cfg)
            baseline = full_scan_baseline(self.records, predicates)
            try:
                outcome = execute_indexed_query(
                    self.blocks,
                    self.layout["encoded_blocks"],
                    self.layout["index_entries"],
                    predicates,
                )
            except AllBlocksExcluded:
                self.assertEqual(baseline, [])
                continue
            self.assertEqual(
                [(row["accept_time_ms"], row["txn_id"]) for row in outcome["rows"]],
                [(row["accept_time_ms"], row["txn_id"]) for row in baseline],
                query["query_id"],
            )
            self.assertLessEqual(
                outcome["decoded_bytes_total"],
                len(self.records) * 8 * len(COLUMN_ORDER),
            )

    def test_absent_value_excludes_every_block(self) -> None:
        predicates = validate_predicates(
            [{"column": "merchant_id", "op": "eq", "value": 9999}], self.cfg
        )
        with self.assertRaises(AllBlocksExcluded) as ctx:
            execute_indexed_query(
                self.blocks,
                self.layout["encoded_blocks"],
                self.layout["index_entries"],
                predicates,
            )
        self.assertEqual(ctx.exception.code, ERR_ALL_BLOCKS_EXCLUDED)
        self.assertEqual(full_scan_baseline(self.records, predicates), [])

    def test_invalid_predicates_raise_defined_codes(self) -> None:
        cases = [
            ([{"column": "card_no", "op": "eq", "value": 1}], ERR_UNKNOWN_COLUMN),
            ([{"column": "status_code", "op": "regex", "value": 1}], ERR_UNSUPPORTED_OP),
            ([{"column": "amount_cent", "op": "gte", "value": -1}], ERR_INVALID_PARAM),
            (
                [{"column": "accept_time_ms", "op": "between",
                  "low": 10**18, "high": 10**18 + 1}],
                ERR_INVALID_PARAM,
            ),
            ([{"column": "merchant_id", "op": "eq", "value": "X"}], ERR_INVALID_PARAM),
        ]
        for predicates, code in cases:
            with self.assertRaises(KernelError) as ctx:
                validate_predicates(predicates, self.cfg)
            self.assertEqual(ctx.exception.code, code)

    def test_stats_report_cardinality_and_range(self) -> None:
        stat = compute_column_stat("status_code", self.blocks[0].columns["status_code"])
        self.assertGreaterEqual(stat.distinct_count, 1)
        self.assertIsNotNone(stat.min_value)
        self.assertGreaterEqual(stat.max_value, stat.min_value)


class StoreReuseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(ROOT / "config.json")
        self.records = generate_records(self.cfg)
        self.blocks = partition_records(self.records, self.cfg)
        self.layout = build_layout(self.blocks, self.cfg, "balanced", 2)
        self.tmp = tempfile.TemporaryDirectory()
        self.store_dir = Path(self.tmp.name) / "store"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_load_reuse_and_verify(self) -> None:
        save_store(
            self.store_dir,
            self.cfg,
            "balanced",
            2,
            self.blocks,
            self.layout["encoded_blocks"],
            self.layout["index_entries"],
            self.layout["encoding_summary"],
        )
        manifest, data_blob = load_store(self.store_dir, self.cfg)
        self.assertEqual(manifest["fingerprint"], layout_fingerprint(self.cfg, "balanced", 2))
        self.assertEqual(len(manifest["blocks"]), len(self.blocks))

    def test_fingerprint_mismatch_rejected(self) -> None:
        save_store(
            self.store_dir,
            self.cfg,
            "balanced",
            2,
            self.blocks,
            self.layout["encoded_blocks"],
            self.layout["index_entries"],
            self.layout["encoding_summary"],
        )
        altered = copy.deepcopy(self.cfg)
        altered["generator"]["seed"] = self.cfg["generator"]["seed"] + 1
        with self.assertRaises(KernelError) as ctx:
            load_store(self.store_dir, altered)
        self.assertEqual(ctx.exception.code, ERR_STORE_FINGERPRINT_MISMATCH)

    def test_corrupt_manifest_and_index_detected(self) -> None:
        save_store(
            self.store_dir,
            self.cfg,
            "balanced",
            2,
            self.blocks,
            self.layout["encoded_blocks"],
            self.layout["index_entries"],
            self.layout["encoding_summary"],
        )
        manifest_path = self.store_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["skip_index"][0]["columns"]["merchant_id"]["values"].append(424242)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(KernelError) as ctx:
            load_store(self.store_dir, self.cfg)
        self.assertIn(ctx.exception.code, {ERR_MANIFEST_CORRUPT, ERR_INDEX_CORRUPT})

    def test_checksum_valid_but_content_mismatch_detected(self) -> None:
        other_layout = build_layout(self.blocks, self.cfg, "balanced", 4)
        rogue = other_layout["index_entries"]
        for entry in rogue:
            entry["checksum"] = entry_checksum(entry)
        with self.assertRaises(KernelError) as ctx:
            verify_index_against_blocks(rogue, self.blocks, self.cfg, 2)
        self.assertEqual(ctx.exception.code, ERR_INDEX_CORRUPT)


class BenchmarkTest(unittest.TestCase):
    def test_all_combos_consistent_with_baseline(self) -> None:
        cfg = load_config(ROOT / "config.json")
        records = generate_records(cfg)
        blocks = partition_records(records, cfg)
        queries = generate_queries(cfg, records)["valid"]
        report = run_benchmark(records, blocks, cfg, queries)
        self.assertEqual(report["combo_count"], 9)
        self.assertTrue(all(combo["all_results_consistent"] for combo in report["combos"]))
        # 粒度越大，聚合扫描块数不应减少（条目更粗，排除能力更弱）。
        by_granularity = {}
        for combo in report["combos"]:
            if combo["profile"] == "balanced":
                by_granularity[combo["granularity"]] = combo["aggregate_scanned_blocks"]
        self.assertLessEqual(by_granularity[1], by_granularity[2])
        self.assertLessEqual(by_granularity[2], by_granularity[4])


if __name__ == "__main__":
    unittest.main()
