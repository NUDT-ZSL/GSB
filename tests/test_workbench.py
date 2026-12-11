from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from buoy_merge.acceptance import DEFAULT_BUDGET
from buoy_merge.conflicts import adjudicate, build_review_list
from buoy_merge.data import (
    TASKS,
    build_all_task_data,
    inconsistency_list,
    load_samples,
    load_vocab,
)
from buoy_merge.errors import BusinessError, E_ADAPTER_SHAPE
from buoy_merge.evaluate import (
    predict_all,
    predictions_equal,
    tensor_max_abs_diff,
)
from buoy_merge.io_utils import load_tensors, read_json, save_tensors
from buoy_merge.lora import Adapter, builtin_adapter_paths, load_adapter, merge_adapters, validate_adapter
from buoy_merge.model_np import ModelConfig, base_shape_errors
from buoy_merge.paths import (
    ADAPTER_DIR,
    BASE_CONFIG,
    BASE_WEIGHTS,
    SAMPLES_DB,
    VOCAB,
)


class WorkbenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = load_tensors(BASE_WEIGHTS)
        cls.config = ModelConfig.from_dict(read_json(BASE_CONFIG))
        cls.vocab = load_vocab(VOCAB)
        cls.samples = load_samples(SAMPLES_DB)
        cls.adapters = [
            load_adapter(path, cls.base, cls.config)
            for path in builtin_adapter_paths(ADAPTER_DIR)
        ]
        cls.task_data = build_all_task_data(
            cls.samples, cls.vocab, cls.config.max_position_embeddings
        )

    def test_base_shapes_match_four_layer_hidden_64(self) -> None:
        self.assertEqual(base_shape_errors(self.config, self.base), [])
        corrupt = dict(self.base)
        corrupt["blocks.0.q_proj.weight"] = corrupt["blocks.0.q_proj.weight"][:, :-1]
        errors = base_shape_errors(self.config, corrupt)
        self.assertTrue(any("blocks.0.q_proj.weight" in item for item in errors))

    def test_adapter_shape_error_identifies_adapter(self) -> None:
        adapter = self.adapters[0]
        tensors = {key: value.copy() for key, value in adapter.tensors.items()}
        prefix = adapter.declared_targets[0]
        b = tensors[f"{prefix}.lora_B"]
        tensors[f"{prefix}.lora_B"] = np.zeros((b.shape[0] + 1, b.shape[1]), dtype=np.float32)
        bad = Adapter(
            adapter_id="bad_demo",
            task=adapter.task,
            rank=adapter.rank,
            alpha=adapter.alpha,
            target_modules=list(adapter.target_modules),
            tensors=tensors,
            declared_targets=list(adapter.declared_targets),
            target_prefix=dict(adapter.target_prefix),
        )
        with self.assertRaises(BusinessError) as ctx:
            validate_adapter(bad, self.base, self.config)
        self.assertEqual(ctx.exception.code, E_ADAPTER_SHAPE)
        self.assertEqual(ctx.exception.adapter_id, "bad_demo")

    def test_merge_is_order_and_scale_invariant(self) -> None:
        default, _ = merge_adapters(self.base, self.adapters, self.config, budget=DEFAULT_BUDGET)
        order = ["repair", "sea_state", "sensor"]
        scales = {"sea_state": 0.75, "sensor": 1.30, "repair": 0.80}
        other, _ = merge_adapters(
            self.base,
            list(reversed(self.adapters)),
            self.config,
            budget=DEFAULT_BUDGET,
            scale_overrides=scales,
            input_order=order,
        )
        self.assertEqual(tensor_max_abs_diff(default, other), 0.0)

    def test_uncovered_modules_unchanged_and_single_coverage_merged(self) -> None:
        merged, stats = merge_adapters(self.base, self.adapters, self.config, budget=DEFAULT_BUDGET)
        uncovered = [name for name in self.base if name not in stats["coverage"]]
        self.assertTrue(uncovered)
        for name in uncovered:
            np.testing.assert_array_equal(merged[name], self.base[name])
        single = [
            module for module, ids in stats["coverage"].items() if len(ids) == 1
        ]
        self.assertTrue(single)
        for module in single:
            self.assertGreater(stats["per_module_max_abs_diff"][module], 0.0)

    def test_save_reload_and_predictions_identical(self) -> None:
        merged, _ = merge_adapters(self.base, self.adapters, self.config, budget=DEFAULT_BUDGET)
        subset = self.samples[:24]
        before = predict_all(merged, self.config, subset, self.vocab, self.config.max_position_embeddings)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "merged.safetensors"
            save_tensors(path, merged)
            loaded = load_tensors(path)
        self.assertLessEqual(tensor_max_abs_diff(merged, loaded), 1.0e-6)
        after = predict_all(loaded, self.config, subset, self.vocab, self.config.max_position_embeddings)
        self.assertTrue(predictions_equal(before, after))

    def test_missing_labels_excluded_and_inconsistency_stable(self) -> None:
        items = inconsistency_list(self.samples)
        digest = hashlib.sha256(
            json.dumps(items, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.assertEqual(digest, hashlib.sha256(
            json.dumps(inconsistency_list(self.samples), ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest())
        for task in TASKS:
            self.assertEqual(len(self.task_data[task]), sum(1 for s in self.samples if task in s.labels))

    def test_review_lists_meet_yield_and_coverage_rules(self) -> None:
        merged, _ = merge_adapters(self.base, self.adapters, self.config, budget=DEFAULT_BUDGET)
        predictions = predict_all(
            merged, self.config, self.samples, self.vocab, self.config.max_position_embeddings
        )
        rows = adjudicate(self.samples, predictions)
        low = build_review_list(self.samples, rows, 0.05)
        coverage = build_review_list(self.samples, rows, 0.07)
        self.assertGreaterEqual(low["verdict_correction_precision"], 0.5)
        self.assertGreaterEqual(low["gold_conflict_precision"], 0.5)
        self.assertTrue(low["not_single_task_compression"])
        self.assertTrue(coverage["covers_all_conflict_types"])
        self.assertTrue(coverage["not_single_task_compression"])

    def test_numpy_matches_torch_reference(self) -> None:
        try:
            import torch

            from scripts.build_local_env import TinyBuoyTorch
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"torch reference unavailable: {exc}")
        from buoy_merge.data import encode_text
        from buoy_merge.model_np import TinyBuoyModel

        ids = []
        masks = []
        for sample in self.samples[:8]:
            token_ids, mask = encode_text(sample.text, self.vocab, self.config.max_position_embeddings)
            ids.append(token_ids)
            masks.append(mask)
        ids_array = np.stack(ids)
        mask_array = np.stack(masks).astype(np.float32)
        np_model = TinyBuoyModel(self.config, self.base)
        np_hidden = np_model.forward_hidden(ids_array, mask_array)

        torch_model = TinyBuoyTorch(vocab_size=self.config.vocab_size)
        state = torch_model.state_dict()
        for key, value in self.base.items():
            state[key] = torch.from_numpy(value)
        torch_model.load_state_dict(state)
        torch_model.eval()
        with torch.no_grad():
            torch_hidden = torch_model.forward_hidden(
                torch.from_numpy(ids_array.astype(np.int64)),
                torch.from_numpy(mask_array),
            ).numpy()
        self.assertLess(float(np.max(np.abs(np_hidden - torch_hidden))), 1.0e-5)


if __name__ == "__main__":
    unittest.main()

