"""Acceptance-oriented unit tests for the deterministic oral-history pipeline."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from oral_history.config import merge_config
from oral_history.generator import corpus_bytes, generate_corpus
from oral_history.index import EmbeddingIndex
from oral_history.model import (
    DualTowerEncoder,
    initialize_model,
    masked_info_nce,
    tower_backward,
    tower_forward,
)
from oral_history.pairs import CONFUSION_TYPES, build_pairs
from oral_history.tokenizer import (
    PAD_TOKEN,
    SEP_TOKEN,
    TRUNC_TOKEN,
    build_vocabulary,
    encode_and_pad,
    remove_fillers,
    token_records,
)
from oral_history.training import (
    _apply_pseudo_negative_threshold,
    _entry_index,
    _masks_for_paragraphs,
    mine_hard_negatives,
    train_configuration,
)


def small_config(**overrides):
    config = merge_config(
        {
            "seed": 12345,
            "output_dir": "artifacts/test",
            "data": {
                "num_people": 10,
                "num_places": 5,
                "num_events": 30,
                "paragraphs_per_event": 2,
                "train_ratio": 0.7,
                "val_ratio": 0.15,
                "max_length": 36,
                "min_frequency": 1,
                "filler_rate": 0.6,
                "pseudo_negative_rate": 0.2,
            },
            "training": {
                "dimensions": [16],
                "temperatures": [0.08],
                "epochs": 10,
                "batch_size": 16,
                "learning_rate": 0.02,
                "weight_decay": 0.0001,
                "hard_negative_count": 2,
                "hard_negative_weight": 1.8,
                "pseudo_negative_similarity_threshold": 0.6,
                "grad_clip": 5.0,
                "init_scale": 0.08,
            },
            "retrieval": {"top_k": 5, "index_dir": "index"},
        }
    )
    for key, value in overrides.items():
        if isinstance(value, dict):
            config[key].update(value)
        else:
            config[key] = value
    return config


class GeneratorTests(unittest.TestCase):
    def test_generation_is_byte_identical_and_manifest_matches(self):
        config = small_config()
        first = generate_corpus(config)
        second = generate_corpus(config)
        self.assertEqual(corpus_bytes(first), corpus_bytes(second))
        self.assertEqual(
            first["manifest"]["content_sha256"],
            second["manifest"]["content_sha256"],
        )
        self.assertTrue(all(len(row["related_entry_ids"]) == 3 for row in first["paragraphs"]))
        self.assertTrue(
            all(
                row["primary_entry_id"] in row["related_entry_ids"]
                for row in first["paragraphs"]
            )
        )
        self.assertGreater(first["manifest"]["alias_collision_people"], 0)
        self.assertEqual(set(first["manifest"]["split_counts"]), {"train", "val", "test"})

    def test_each_event_has_a_training_paragraph(self):
        corpus = generate_corpus(small_config())
        training_events = {
            row["event_id"] for row in corpus["paragraphs"] if row["split"] == "train"
        }
        self.assertEqual(
            training_events,
            {row["event_id"] for row in corpus["events"]},
        )


class TokenizerTests(unittest.TestCase):
    def test_fillers_removed_and_truncation_marked(self):
        text = "嗯，那个，就是说阿海在东关街参加夜班交接，然后一只铝饭盒的事大家都记得。"
        cleaned = remove_fillers(text)
        for filler in ("嗯", "那个", "就是说", "然后"):
            self.assertNotIn(filler, cleaned)
        vocab = build_vocabulary([cleaned], min_frequency=1)
        encoded = encode_and_pad(cleaned * 4, vocab, max_length=8)
        self.assertTrue(encoded["truncated"])
        self.assertEqual(encoded["truncation_marker"], TRUNC_TOKEN)
        self.assertEqual(encoded["tokens"][-1], TRUNC_TOKEN)
        self.assertEqual(len(encoded["token_ids"]), 8)
        self.assertGreater(encoded["dropped_token_count"], 0)
        short = encode_and_pad("阿海在东关街", vocab, max_length=16)
        self.assertFalse(short["truncated"])
        self.assertEqual(short["tokens"][-1], SEP_TOKEN)
        self.assertEqual(short["token_ids"][-1], vocab.index(PAD_TOKEN))


class PairAndMiningTests(unittest.TestCase):
    def test_both_confusion_types_have_source_ids(self):
        corpus = generate_corpus(small_config(seed=777))
        rows, summary = build_pairs(corpus["paragraphs"], corpus["entries"])
        self.assertEqual(summary["missing_negative_pairs"], [])
        for paragraph in corpus["paragraphs"]:
            paragraph_rows = [
                row for row in rows if row["source_paragraph_id"] == paragraph["paragraph_id"]
            ]
            categories = {
                row["confusion_type"] for row in paragraph_rows if row["relation"] == "negative"
            }
            self.assertEqual(categories, set(CONFUSION_TYPES))
            for row in paragraph_rows:
                self.assertEqual(row["source_paragraph_id"], paragraph["paragraph_id"])
                self.assertTrue(row["source_entry_id"])

    def test_hard_negative_category_is_computed_from_metadata(self):
        corpus = generate_corpus(small_config(seed=888))
        entries = corpus["entries"]
        index = _entry_index(entries)
        paragraph = corpus["paragraphs"][0]
        anchor = np.zeros((1, 8), dtype=np.float64)
        anchor[0, 0] = 1.0
        candidate = next(
            row
            for row in corpus["events"]
            if row["place_id"] == paragraph["place_id"]
            and row["person_id"] != paragraph["person_id"]
        )
        chosen_embedding = np.zeros((len(entries), 8), dtype=np.float64)
        chosen_embedding[:, 0] = -1.0
        chosen_embedding[index[candidate["entry_id"]]] = 1.0
        positive_mask = np.zeros((1, len(entries)), dtype=bool)
        positive_mask[0, index[paragraph["primary_entry_id"]]] = True
        allowed = np.ones((1, len(entries)), dtype=bool)
        hard_columns, _, stats, _ = mine_hard_negatives(
            anchor,
            chosen_embedding,
            positive_mask,
            allowed,
            [paragraph],
            entries,
            count=1,
        )
        self.assertEqual(
            entries[int(hard_columns[0, 0])]["entry_id"], candidate["entry_id"]
        )
        self.assertEqual(stats["selected_counts"]["same_place_diff_person"], 1)

    def test_pseudo_negative_threshold_is_audited(self):
        corpus = generate_corpus(small_config(seed=999))
        paragraph = next(
            row for row in corpus["paragraphs"] if row["generator_pseudo_negative_entry_ids"]
        )
        entries = corpus["entries"]
        index = _entry_index(entries)
        pseudo_id = paragraph["generator_pseudo_negative_entry_ids"][0]
        embeddings = np.zeros((len(entries), 4), dtype=np.float64)
        anchor = np.zeros((1, 4), dtype=np.float64)
        anchor[0, 0] = 1.0
        embeddings[index[pseudo_id], 0] = 1.0
        allowed = np.ones((1, len(entries)), dtype=bool)
        _, filtered, above, scores, above_scores = _apply_pseudo_negative_threshold(
            anchor,
            embeddings,
            [paragraph],
            index,
            0.6,
            allowed,
        )
        self.assertEqual(filtered, 1)
        self.assertEqual(above, 1)
        self.assertEqual(len(scores), 1)
        self.assertEqual(len(above_scores), 1)


class GradientAndTrainingTests(unittest.TestCase):
    def test_manual_backprop_matches_finite_difference(self):
        vocab = [PAD_TOKEN, "[UNK]", "[CLS]", "[SEP]", TRUNC_TOKEN, "阿", "海", "街"]
        dimension = 4
        params = initialize_model(
            len(vocab), dimension, seed=42, init_scale=0.1, pad_id=0
        )
        paragraph_ids = np.array([[2, 5, 6, 1], [2, 6, 7, 1]], dtype=np.int64)
        entry_ids = np.array([[2, 7, 5, 1], [2, 5, 6, 1]], dtype=np.int64)
        pe = __import__(
            "oral_history.model", fromlist=["sinusoidal_position_encoding"]
        ).sinusoidal_position_encoding(4, dimension)

        def calculate(parameters):
            p, pcache = tower_forward(parameters, "paragraph", paragraph_ids, pe, 0)
            e, ecache = tower_forward(parameters, "entry", entry_ids, pe, 0)
            positive = np.array([[True, False], [False, True]])
            result = masked_info_nce(
                p, e, positive, np.ones((2, 2), dtype=bool), 0.1, need_gradients=True
            )
            gp = tower_backward(
                parameters, "paragraph", pcache, result["grad_paragraph_embeddings"], 0
            )
            ge = tower_backward(
                parameters, "entry", ecache, result["grad_entry_embeddings"], 0
            )
            return result["loss"], gp, ge

        loss, gp, ge = calculate(params)
        epsilon = 1e-5
        for key, grad in (
            ("paragraph_output_bias", gp["paragraph_output_bias"]),
            ("entry_token_embedding", ge["entry_token_embedding"]),
        ):
            for index in ((0,) if "bias" in key else ((5, 1),)):
                original = params[key].copy()
                params[key][index] += epsilon
                plus, _, _ = calculate(params)
                params[key][index] -= 2 * epsilon
                minus, _, _ = calculate(params)
                params[key] = original
                numeric = (plus - minus) / (2 * epsilon)
                self.assertAlmostEqual(
                    float(np.asarray(grad[index]).reshape(-1)[0]),
                    float(np.asarray(numeric).reshape(-1)[0]),
                    places=4,
                    msg=f"gradient mismatch for {key}{index}",
                )
        self.assertGreater(loss, 0.0)

    def test_repeated_training_has_identical_loss_sequence(self):
        config = small_config(
            seed=31415,
            data={"num_events": 24, "num_people": 8, "num_places": 5},
            training={"dimensions": [16], "temperatures": [0.08], "epochs": 12},
        )
        corpus = generate_corpus(config)
        train_texts = [
            row["text"] for row in corpus["paragraphs"] if row["split"] == "train"
        ]
        vocab, paragraph_tokens, entry_tokens, _ = token_records(
            corpus["paragraphs"],
            corpus["entries"],
            train_texts + [row["text"] for row in corpus["entries"]],
            config["data"]["max_length"],
            config["data"]["min_frequency"],
        )
        train_paragraphs = [row for row in corpus["paragraphs"] if row["split"] == "train"]
        val_paragraphs = [row for row in corpus["paragraphs"] if row["split"] == "val"]
        first_model, first_history = train_configuration(
            config,
            16,
            0.08,
            train_paragraphs,
            val_paragraphs,
            corpus["entries"],
            paragraph_tokens,
            entry_tokens,
            vocab,
        )
        second_model, second_history = train_configuration(
            config,
            16,
            0.08,
            train_paragraphs,
            val_paragraphs,
            corpus["entries"],
            paragraph_tokens,
            entry_tokens,
            vocab,
        )
        self.assertEqual(
            [row["loss"] for row in first_history],
            [row["loss"] for row in second_history],
        )
        self.assertEqual(
            [row["positive_mean_similarity"] for row in first_history],
            [row["positive_mean_similarity"] for row in second_history],
        )
        for key in first_model.params:
            np.testing.assert_array_equal(first_model.params[key], second_model.params[key])
        self.assertFalse(
            np.array_equal(
                first_model.params["paragraph_token_embedding"],
                first_model.params["entry_token_embedding"],
            )
        )
        final_stats = first_history[-1]["hard_negative_stats"]
        self.assertGreaterEqual(
            final_stats["selected_count"],
            0,
        )
        self.assertIn("same_place_diff_person", final_stats["selected_shares"])
        self.assertIn("same_person_diff_event", final_stats["selected_shares"])
        self.assertGreater(
            final_stats["pseudo_negative_pairs_filtered"],
            0,
        )


class IndexTests(unittest.TestCase):
    def test_same_text_is_cached_per_config_fingerprint(self):
        vocab = [PAD_TOKEN, "[UNK]", "[CLS]", "[SEP]", TRUNC_TOKEN, "阿", "海", "东", "街"]
        model = DualTowerEncoder.create(vocab, dimension=8, max_length=16, seed=7, init_scale=0.1)
        entries = [
            {
                "entry_id": "EVT-1",
                "entry_type": "event",
                "text": "阿海在东关街",
                "person_id": "PER-1",
                "place_id": "PLC-1",
                "event_id": "EVT-1",
            },
            {
                "entry_id": "EVT-2",
                "entry_type": "event",
                "text": "阿海在西关街",
                "person_id": "PER-1",
                "place_id": "PLC-2",
                "event_id": "EVT-2",
            },
        ]
        from oral_history.tokenizer import encode_and_pad

        ids = np.asarray(
            [encode_and_pad(row["text"], vocab, 16)["token_ids"] for row in entries],
            dtype=np.int64,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            index = EmbeddingIndex.build(
                Path(temp_dir) / "index",
                model,
                entries,
                ids,
                fingerprint="fingerprint-A",
                top_k=2,
            )
            first = index.query(
                model,
                "嗯，阿海在东关街",
                "fingerprint-A",
                related_entry_ids=["EVT-1"],
            )
            self.assertFalse(first["cache_hit"])
            self.assertEqual(len(first["embedding"]), 8)
            self.assertEqual(len(first["candidates"]), 2)
            second = index.query(model, "嗯，阿海在东关街", "fingerprint-A")
            self.assertTrue(second["cache_hit"])
            self.assertEqual(second["record_id"], first["record_id"])
            third = index.query(model, "嗯，阿海在东关街", "fingerprint-B")
            self.assertFalse(third["cache_hit"])
            self.assertNotEqual(third["config_fingerprint"], first["config_fingerprint"])
            self.assertEqual(third["supersedes_record_id"], first["record_id"])


if __name__ == "__main__":
    unittest.main()

