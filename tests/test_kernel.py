import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from termbatch.audit import audit_request
from termbatch.compare import compare_run, load_saved_run
from termbatch.errors import BatchInputError
from termbatch.generate import generate_dataset
from termbatch.kernel import RunConfig, process_batch, write_outputs
from termbatch.schema import (
    load_labels,
    load_params,
    load_reference,
    load_requests,
)


class KernelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        generate_dataset(cls.root / "base", n_requests=240, seed=424242, shuffle_seed=991)
        cls.params = load_params(cls.root / "base" / "matcher_params.npz")
        cls.labels, cls.token_map = load_labels(
            cls.root / "base" / "labels.tsv", cls.params.n_labels
        )
        cls.table = load_requests(
            cls.root / "base" / "requests.tsv",
            vocab_size=cls.params.vocab_size,
            token_map=cls.token_map,
        )
        cls.reference = load_reference(
            cls.root / "base" / "reference" / "reference_outputs.npz"
        )

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def test_reference_alignment_and_matrix(self):
        baseline = None
        for order in ("source", "ascending", "descending", "shards"):
            for width in (1, 7, 32):
                with self.subTest(order=order, width=width):
                    run = process_batch(
                        self.table, self.params, self.labels,
                        RunConfig(microbatch_size=width, order=order, shards=4),
                    )
                    comparison = compare_run(run, self.reference, self.table)
                    self.assertTrue(comparison["passed"], comparison["issues"][:5])
                    self.assertEqual(comparison["rank_mismatch_requests"], 0)
                    self.assertLessEqual(comparison["probability_max_abs_diff"], 2e-5)
                    self.assertLessEqual(comparison["contribution_relative_max"], 1e-6)
                    if baseline is None:
                        baseline = run
                    else:
                        self.assertEqual(baseline.ranking_diff(run), 0)
                        self.assertLessEqual(
                            float(np.max(np.abs(baseline.probabilities - run.probabilities))),
                            2e-5,
                        )

    def test_output_order_is_submission_order(self):
        run = process_batch(
            self.table, self.params, self.labels,
            RunConfig(microbatch_size=7, order="descending"),
        )
        self.assertTrue(np.array_equal(run.table.seq, np.arange(len(self.table))))
        self.assertEqual(run.n_requests, len(self.table))
        self.assertEqual(len(set(self.table.seq.tolist())), len(self.table))

    def test_empty_requests_have_no_candidates(self):
        run = process_batch(self.table, self.params, self.labels, RunConfig(order="shards"))
        empty = np.flatnonzero(self.table.valid_len == 0)
        self.assertGreater(len(empty), 0)
        for position in empty.tolist():
            self.assertEqual(run.status[position], "empty")
            self.assertTrue(run.excluded[position])
            self.assertEqual(run.candidates(position), [])
            self.assertTrue(np.all(run.rankings[position] < 0))

    def test_duplicate_ids_are_independent_rows(self):
        counts = {}
        for request_id in self.table.request_id:
            counts[request_id] = counts.get(request_id, 0) + 1
        repeated = [request_id for request_id, count in counts.items() if count > 1]
        self.assertGreater(len(repeated), 0)
        run = process_batch(self.table, self.params, self.labels, RunConfig(order="ascending"))
        for request_id in repeated:
            positions = [i for i, value in enumerate(self.table.request_id) if value == request_id]
            self.assertEqual(len(positions), counts[request_id])
            for position in positions:
                self.assertIn(position, run.duplicate_positions)
                self.assertEqual(run.duplicate_positions[position], positions)
            # Duplicated content must score identically while remaining separate.
            first = positions[0]
            for position in positions[1:]:
                self.assertTrue(np.array_equal(
                    run.rankings[first], run.rankings[position]
                ))

    def test_padding_tokens_do_not_affect_scores(self):
        modified = copy.deepcopy(self.table)
        n = len(modified.seq)
        for position in range(n):
            total_start = int(modified.total_offsets[position])
            total_end = int(modified.total_offsets[position + 1])
            valid_end = total_start + int(modified.valid_len[position])
            if valid_end < total_end:
                modified.total_ids[valid_end:total_end] = (
                    modified.total_ids[valid_end:total_end] + 17
                ) % self.params.vocab_size
        first = process_batch(self.table, self.params, self.labels, RunConfig(order="ascending", microbatch_size=8))
        second = process_batch(modified, self.params, self.labels, RunConfig(order="descending", microbatch_size=32))
        self.assertTrue(np.array_equal(first.rankings, second.rankings))
        self.assertLessEqual(
            float(np.max(np.abs(first.probabilities - second.probabilities))), 0.0
        )

    def test_external_shard_assignment_is_invariant(self):
        shard_map = {}
        for seq in self.table.seq.tolist():
            shard_map[int(seq)] = "shard-" + str(int(seq) % 7)
        sharded = process_batch(
            self.table, self.params, self.labels,
            RunConfig(microbatch_size=13, order="shards", shard_map=shard_map, shards=7),
        )
        plain = process_batch(
            self.table, self.params, self.labels,
            RunConfig(microbatch_size=1, order="source"),
        )
        self.assertEqual(sharded.ranking_diff(plain), 0)
        self.assertLessEqual(
            float(np.max(np.abs(sharded.probabilities - plain.probabilities))), 2e-5
        )

    def test_audit_matches_saved_output(self):
        run = process_batch(self.table, self.params, self.labels, RunConfig(order="shards", microbatch_size=9))
        out = self.root / "run-audit"
        write_outputs(run, out)
        seq = int(self.table.seq[5])
        records = audit_request(
            self.table, self.params, self.labels, out, request_seq=seq,
        )
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertTrue(record["saved_output_consistent"])
        self.assertEqual(record["request_seq"], seq)
        expected = run.candidates(5)
        self.assertEqual(record["ranking"], [item["label_index"] for item in expected])
        if expected:
            self.assertEqual(len(record["segments"]), int(self.table.valid_len[5]))
            self.assertEqual(record["padding_contribution_total"], 0.0)

    def test_invalid_mask_and_duplicate_seq_raise_readable_errors(self):
        bad_mask = self.root / "bad-mask.tsv"
        bad_mask.write_text(
            "request_seq\trequest_id\tfragments\tvalid_len\tpad_len\tmask\n"
            "0\tQ0\t10 11 12\t2\t1\t011\n",
            encoding="utf-8",
        )
        with self.assertRaises(BatchInputError) as context:
            load_requests(
                bad_mask, vocab_size=self.params.vocab_size,
                token_map=self.token_map,
            )
        self.assertIn("line", str(context.exception))
        self.assertIn("tail-padded", str(context.exception))

        duplicate_seq = self.root / "duplicate-seq.tsv"
        duplicate_seq.write_text(
            "request_seq\trequest_id\tfragments\tvalid_len\tpad_len\tmask\n"
            "7\tQ0\t10 11\t2\t0\t11\n"
            "7\tQ1\t12 13\t2\t0\t11\n",
            encoding="utf-8",
        )
        with self.assertRaises(BatchInputError) as context:
            load_requests(
                duplicate_seq, vocab_size=self.params.vocab_size,
                token_map=self.token_map,
            )
        self.assertIn("duplicate request_seq", str(context.exception))

        bad_id = self.root / "bad-id.tsv"
        bad_id.write_text(
            "request_seq\trequest_id\tfragments\tvalid_len\tpad_len\tmask\n"
            "0\tQ0\t99999\t1\t0\t1\n",
            encoding="utf-8",
        )
        table = load_requests(
            bad_id, vocab_size=self.params.vocab_size, token_map=self.token_map,
        )
        with self.assertRaises(BatchInputError) as context:
            process_batch(table, self.params, self.labels, RunConfig())
        self.assertIn("line 2", str(context.exception))

    def test_jsonl_and_headerless_tsv_adapters(self):
        jsonl = self.root / "requests.jsonl"
        rows = [
            {
                "request_seq": 0,
                "request_id": "J0",
                "fragments": [1, 2, 3],
                "valid_len": 2,
                "pad_len": 1,
                "mask": [1, 1, 0],
            },
            {
                "请求序号": 1,
                "请求标识": "J1",
                "术语串": "",
                "有效片段长度": 0,
                "尾部补齐长度": 0,
                "片段级有效掩码": "",
            },
        ]
        jsonl.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
        table = load_requests(
            jsonl, vocab_size=self.params.vocab_size, token_map=self.token_map
        )
        self.assertEqual(table.seq.tolist(), [0, 1])
        self.assertEqual(table.valid_len.tolist(), [2, 0])

        headerless = self.root / "headerless.tsv"
        headerless.write_text("0\tH0\t1 2 3\t2\t1\t110\n", encoding="utf-8")
        table = load_requests(
            headerless, vocab_size=self.params.vocab_size, token_map=self.token_map
        )
        self.assertEqual(table.total_len.tolist(), [3])
        self.assertEqual(table.valid_len.tolist(), [2])


if __name__ == "__main__":
    unittest.main()

