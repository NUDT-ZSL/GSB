"""Unit and integration tests for the contract review toolkit."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from contract_review.config import Box, Config
from contract_review.candidates import Candidate, deduplicate_candidates
from contract_review.errors import DecodeError, SchemaError
from contract_review.heatmap import segment_heatmap, smooth_normalize_heat
from contract_review.ingest import load_page_bundle, load_label_file
from contract_review.metrics import (
    evaluate_ground_truth,
    evaluate_scenario_anomalies,
)
from contract_review.model import MILClassifier
from contract_review.pipeline import ContractReviewPipeline
from contract_review.storage import ResultStore
from contract_review.synthetic import (
    generate_dataset,
    iter_page_dirs,
    render_page,
)


class BoxTests(unittest.TestCase):
    def test_iou_and_containment(self) -> None:
        a = Box(0, 0, 100, 100)
        b = Box(50, 50, 150, 150)
        self.assertAlmostEqual(a.iou(b), 2500 / 17500, places=4)
        self.assertAlmostEqual(a.containment(b), 2500 / 10000, places=4)
        self.assertEqual(a.intersection(b), Box(50, 50, 100, 100))


class GenerationTests(unittest.TestCase):
    def test_render_is_reproducible(self) -> None:
        cfg = Config(seed=123)
        first = render_page("P-T-1", "normal", cfg, page_seed=999)
        second = render_page("P-T-1", "normal", cfg, page_seed=999)
        self.assertTrue(
            np.array_equal(np.array(first.image), np.array(second.image))
        )
        self.assertEqual(first.meta, second.meta)
        self.assertEqual(first.meta["labels"]["seal"], 1)
        self.assertIsNotNone(first.meta["ground_truth"]["seal"]["box"])

    def test_dataset_layout_and_bundles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            cfg = Config(seed=7)
            manifest = generate_dataset(
                root, seed=7, train_n=10, batch_n=8, incoming_n=1, cfg=cfg
            )
            self.assertEqual(len(manifest["splits"]["train"]), 10)
            self.assertEqual(len(manifest["splits"]["batch"]), 8)
            for split in ("train", "batch", "incoming"):
                for page_dir in iter_page_dirs(root / split):
                    image, meta, array = load_page_bundle(page_dir)
                    self.assertEqual(image.size, (cfg.width, cfg.height))
                    self.assertEqual(array.shape, (cfg.height, cfg.width))
                    for region in ("seal", "signature"):
                        gt = meta["ground_truth"][region]
                        if gt is not None:
                            box = Box.from_list(gt["box"])
                            self.assertGreaterEqual(box.x0, 0)
                            self.assertLessEqual(box.x1, cfg.width)
                            self.assertGreaterEqual(box.y0, 0)
                            self.assertLessEqual(box.y1, cfg.height)

    def test_decode_and_schema_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_image = root / "bad_image"
            bad_image.mkdir()
            (bad_image / "page.json").write_text(
                json.dumps({
                    "page_id": "ERR-1", "width": 10, "height": 10,
                    "labels": {"seal": 0, "signature": 0},
                    "ground_truth": {"seal": None, "signature": None},
                    "template_version": "template-v1",
                }),
                encoding="utf-8",
            )
            (bad_image / "page.png").write_bytes(b"not a png")
            with self.assertRaises(DecodeError) as ctx:
                load_page_bundle(bad_image)
            self.assertEqual(ctx.exception.code, "E_DECODE")
            self.assertEqual(ctx.exception.page_id, "ERR-1")

            missing = root / "missing"
            missing.mkdir()
            (missing / "page.json").write_text(
                json.dumps({"page_id": "ERR-2", "width": 10, "height": 10}),
                encoding="utf-8",
            )
            (missing / "page.png").write_bytes(b"")
            with self.assertRaises(SchemaError) as ctx:
                load_page_bundle(missing)
            self.assertEqual(ctx.exception.code, "E_SCHEMA")
            self.assertEqual(ctx.exception.page_id, "ERR-2")
            self.assertIn("labels", ctx.exception.field_path)

            corrupt_json = root / "corrupt_json"
            corrupt_json.mkdir()
            (corrupt_json / "page.json").write_text("{broken", encoding="utf-8")
            with self.assertRaises(DecodeError):
                load_label_file(corrupt_json / "page.json")


class FeatureModelHeatmapTests(unittest.TestCase):
    def test_embedding_dim_and_model_roundtrip(self) -> None:
        cfg = Config(seed=1)
        page = render_page("P-F-1", "normal", cfg, page_seed=5)
        gray = np.array(page.image, dtype=np.uint8)
        from contract_review.features import extract_embeddings, embedding_dim

        embedding = extract_embeddings(gray, cfg)
        self.assertEqual(embedding.features.shape, (cfg.grid_rows * cfg.grid_cols,
                                                   embedding_dim(cfg)))
        self.assertTrue(np.all(np.isfinite(embedding.features)))

        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "data"
            generate_dataset(data_root, seed=11, train_n=12, batch_n=4,
                              incoming_n=0, cfg=Config(seed=11))
            pipeline = ContractReviewPipeline(config=Config(seed=11, train_epochs=40))
            model = pipeline.train(data_root, Path(tmp) / "model.npz", seed=3, epochs=40)
            probs = model.page_probabilities(embedding.features)
            for value in probs.values():
                self.assertGreaterEqual(value, 0.0)
                self.assertLessEqual(value, 1.0)
            reloaded = MILClassifier.load(Path(tmp) / "model.npz")
            reloaded_probs = reloaded.page_probabilities(embedding.features)
            for name in ("seal", "signature"):
                self.assertAlmostEqual(probs[name], reloaded_probs[name], places=5)
            heat, info = model.class_activation_heatmap(embedding.features, "seal")
            self.assertEqual(heat.shape[0], cfg.grid_rows * cfg.grid_cols)
            self.assertTrue(np.all(np.isfinite(heat)))
            self.assertIn("saliency", info)

    def test_dual_threshold_segmentation_is_class_independent(self) -> None:
        cfg = Config()
        from contract_review.features import grid_cell_boxes

        boxes = grid_cell_boxes(cfg.height, cfg.width, cfg.grid_rows, cfg.grid_cols)
        rows, cols = cfg.grid_rows, cfg.grid_cols

        # Dual-threshold merge: seed core (1.0) + adjacent mid ring (0.4).
        heat = np.zeros(rows * cols, dtype=np.float32)
        for r in range(24, 27):
            for c in range(16, 19):
                heat[r * cols + c] = 1.0
        for r in range(23, 28):
            for c in range(15, 20):
                idx = r * cols + c
                if heat[idx] == 0.0:
                    heat[idx] = 0.4
        # Isolated mid-level block without a high seed must be discarded.
        heat[2 * cols + 2] = 0.4
        components = segment_heatmap(heat, boxes, cfg, "seal", page_id="T")
        self.assertEqual(len(components), 1)
        comp = components[0]
        self.assertEqual(comp.class_name, "seal")
        self.assertGreaterEqual(len(comp.seed_cells), 1)
        self.assertTrue(any(cell in comp.cells for cell in [(23, 15), (27, 19)]))
        self.assertNotIn((2, 2), comp.cells)
        self.assertEqual(comp.peak, 1.0)

        # Class-specific thresholds: a core at 0.58 clears the signature
        # high threshold (0.56) but not the seal high threshold (0.60).
        class_heat = np.zeros(rows * cols, dtype=np.float32)
        class_heat[25 * cols + 17] = 0.58
        class_heat[25 * cols + 18] = 0.40
        sig_comps = segment_heatmap(class_heat, boxes, cfg, "signature", page_id="T")
        seal_comps = segment_heatmap(class_heat, boxes, cfg, "seal", page_id="T")
        self.assertEqual(len(sig_comps), 1)
        self.assertEqual(seal_comps, [])
        self.assertEqual(sig_comps[0].high_threshold, cfg.heat_high["signature"])
        self.assertEqual(seal_comps, [])


class DedupTests(unittest.TestCase):
    def test_overlapping_candidate_absorption(self) -> None:
        cfg = Config()
        kept_best = Candidate(
            candidate_id="P-seal-C00", class_name="seal",
            box=Box(100, 100, 200, 200), grid_box=Box(100, 100, 200, 200),
            peak=0.95, score=0.92,
        )
        duplicate = Candidate(
            candidate_id="P-seal-C01", class_name="seal",
            box=Box(108, 108, 192, 192), grid_box=Box(108, 108, 192, 192),
            peak=0.90, score=0.80,
        )
        kept, absorbed = deduplicate_candidates([duplicate, kept_best], cfg)
        self.assertEqual([c.candidate_id for c in kept], ["P-seal-C00"])
        self.assertEqual(len(absorbed), 1)
        self.assertEqual(absorbed[0].absorbed_by, "P-seal-C00")
        self.assertTrue(absorbed[0].absorption_reason)
        self.assertEqual(kept[0].absorbed[0]["candidate_id"], "P-seal-C01")


class StorageDriftTests(unittest.TestCase):
    def test_batch_roundtrip_review_order_and_drift(self) -> None:
        cfg = Config(seed=5)
        with tempfile.TemporaryDirectory() as tmp:
            store = ResultStore(Path(tmp) / "store")
            records = [
                {
                    "page_id": "P-1", "config_hash": cfg.detection_fingerprint(),
                    "template_version": cfg.template.version,
                    "candidates": {"seal": [{"candidate_id": "S1", "box": [1, 2, 3, 4]}],
                                   "signature": []},
                    "anomalies": [], "review_status": "pending",
                },
                {
                    "page_id": "P-2", "config_hash": cfg.detection_fingerprint(),
                    "template_version": cfg.template.version,
                    "candidates": {"seal": [], "signature": [
                        {"candidate_id": "G1", "box": [5, 6, 7, 8]}]},
                    "anomalies": [{"code": "MISSING_SEAL"}], "review_status": "pending",
                },
            ]
            store.save_batch("B1", records, cfg, page_dirs=["/tmp/P-1"])
            store.set_review_status("B1", "P-1", "confirmed", reviewer="auditor",
                                    note="ok")
            readback = store.read_batch("B1", cfg)
            self.assertEqual(readback["stale_page_ids"], [])
            p1 = next(r for r in readback["records"] if r["page_id"] == "P-1")
            self.assertEqual(p1["review_status"], "confirmed")
            self.assertEqual(p1["reviewer"], "auditor")
            self.assertEqual(p1["candidates"]["seal"][0]["candidate_id"], "S1")

            changed = Config.from_dict(cfg.to_dict())
            changed.heat_high = {**cfg.heat_high, "seal": 0.97}
            drifted = store.read_batch("B1", changed)
            self.assertEqual(set(drifted["stale_page_ids"]), {"P-1", "P-2"})
            self.assertTrue(
                any("config_changed" in reason for reason in drifted["records"][0]["stale_reasons"])
            )

            template_changed = Config.from_dict(cfg.to_dict())
            template_changed.template.version = "template-v9"
            drifted_t = store.read_batch("B1", template_changed)
            self.assertTrue(
                any("template_version_changed" in reason
                    for reason in drifted_t["records"][0]["stale_reasons"])
            )


class EndToEndMiniTests(unittest.TestCase):
    def test_batch_metrics_and_incremental_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_root = root / "data"
            cfg = Config(seed=777, train_epochs=150, learning_rate=0.02)
            manifest = generate_dataset(
                data_root, seed=777, train_n=24, batch_n=13, incoming_n=1, cfg=cfg
            )
            store = ResultStore(root / "store")
            pipeline = ContractReviewPipeline(config=cfg, store=store)
            pipeline.train(data_root, root / "model.npz", seed=777 + 7, epochs=150)

            batch_dirs = iter_page_dirs(data_root / "batch")
            results = pipeline.run_batch(batch_dirs, "MINI", persist=True)
            records = [r.record for r in results]
            metas = {
                load_label_file(d / "page.json")["page_id"]: load_label_file(d / "page.json")
                for d in batch_dirs
            }
            gt = evaluate_ground_truth(records, metas, cfg.iou_accept)
            for class_name, stats in gt.items():
                self.assertGreaterEqual(
                    stats["coverage"], 0.75,
                    f"{class_name} coverage {stats['coverage']} "
                    f"bad={[p for p in stats['pages'] if not p['matched']]}",
                )
                self.assertGreaterEqual(stats["mean_iou"], 0.55)

            anomalies = evaluate_scenario_anomalies(records, metas)
            self.assertGreaterEqual(anomalies["accuracy"], 0.75,
                                   f"failed rows={[r for r in anomalies['rows'] if not r['pass']]}")

            incoming_dir = iter_page_dirs(data_root / "incoming")[0]
            calls = 0
            original = pipeline.process_dir

            def counting(page_dir):  # type: ignore[no-untyped-def]
                nonlocal calls
                calls += 1
                return original(page_dir)

            pipeline.process_dir = counting  # type: ignore[method-assign]
            inc = pipeline.incremental_page("MINI", incoming_dir)
            pipeline.process_dir = original  # type: ignore[method-assign]
            self.assertEqual(calls, 1)
            self.assertIn(inc.page_id, manifest["splits"]["incoming"])

            report = pipeline.verify_consistency(
                "MINI", batch_dirs + [incoming_dir]
            )
            self.assertTrue(report["consistent"], report["differences"][:5])
            self.assertEqual(report["pages_checked"], len(batch_dirs) + 1)

            readback = store.read_batch("MINI", cfg)
            self.assertEqual(len(readback["records"]), len(batch_dirs) + 1)
            self.assertEqual(readback["stale_page_ids"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
