"""claim_pipeline 单元测试：覆盖分组、权重上限、剔除清单、种子一致性与 HTTP 幂等。"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claim_pipeline.errors import BusinessError  # noqa: E402
from claim_pipeline.io_utils import canonical_dumps, load_json  # noqa: E402
from claim_pipeline.pipeline import analyze, export_result  # noqa: E402
from claim_pipeline.server import create_server  # noqa: E402

DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def make_manifest(samples: list[dict], dim: int | None = None) -> dict:
    manifest = {"dataset_name": "unit", "samples": samples}
    if dim is not None:
        manifest["vector_dim"] = dim
    return manifest


def vec(values: list[float]) -> list[float]:
    return [float(v) for v in values]


BASE_CONFIG = {"seed": 42, "similarity_threshold": 0.9, "num_batches": 3, "batch_size": 5}


class GroupingTests(unittest.TestCase):
    def test_exact_duplicates_group_and_tie_break_by_id(self) -> None:
        v = vec([1.0, 0.0, 0.0, 0.0])
        w = vec([0.0, 1.0, 0.0, 0.0])
        manifest = make_manifest(
            [
                {"sample_id": "S003", "vector": v, "event_type": "e_a", "source_doc_id": "D1"},
                {"sample_id": "S001", "vector": v, "event_type": "e_a", "source_doc_id": "D1"},
                {"sample_id": "S002", "vector": v, "event_type": "e_a", "source_doc_id": "D1"},
                {"sample_id": "S004", "vector": w, "event_type": "e_b", "source_doc_id": "D2"},
            ],
            dim=4,
        )
        result = analyze(manifest, BASE_CONFIG)
        self.assertEqual(result["summary"]["duplicate_group_count"], 1)
        group = result["duplicate_groups"][0]
        self.assertEqual(group["member_sample_ids"], ["S001", "S002", "S003"])
        # 完全相同向量、距离并列 -> 样本编号升序裁定 S001
        self.assertEqual(group["representative_id"], "S001")
        self.assertEqual(group["redundant_sample_ids"], ["S002", "S003"])
        self.assertEqual(result["summary"]["independent_sample_count"], 1)
        self.assertEqual(result["independent_samples"][0]["sample_id"], "S004")

    def test_same_source_forced_same_group_even_below_threshold(self) -> None:
        # 两个正交向量余弦为 0，低于阈值 0.9，但同一来源单证必须同组
        manifest = make_manifest(
            [
                {"sample_id": "S001", "vector": vec([1.0, 0.0]), "event_type": "e_a", "source_doc_id": "INV-9"},
                {"sample_id": "S002", "vector": vec([0.0, 1.0]), "event_type": "e_a", "source_doc_id": "INV-9"},
            ],
            dim=2,
        )
        result = analyze(manifest, {**BASE_CONFIG, "similarity_threshold": 0.9})
        self.assertEqual(result["summary"]["duplicate_group_count"], 1)
        group = result["duplicate_groups"][0]
        self.assertEqual(set(group["member_sample_ids"]), {"S001", "S002"})
        self.assertTrue(group["forced_by_source"])

    def test_threshold_partition(self) -> None:
        # 高相似对成组，低相似独立
        a = np.array([1.0, 0.0, 0.0])
        a2 = a + np.array([0.02, 0.01, 0.0])
        a2 = a2 / np.linalg.norm(a2)
        b = np.array([0.0, 1.0, 0.0])
        manifest = make_manifest(
            [
                {"sample_id": "S001", "vector": a.tolist(), "event_type": "e", "source_doc_id": "D1"},
                {"sample_id": "S002", "vector": a2.tolist(), "event_type": "e", "source_doc_id": "D2"},
                {"sample_id": "S003", "vector": b.tolist(), "event_type": "e", "source_doc_id": "D3"},
            ],
            dim=3,
        )
        result = analyze(manifest, {**BASE_CONFIG, "similarity_threshold": 0.99})
        self.assertEqual(result["summary"]["duplicate_group_count"], 1)
        self.assertEqual(result["duplicate_groups"][0]["member_sample_ids"], ["S001", "S002"])


class ValidationErrorTests(unittest.TestCase):
    def test_threshold_out_of_range_raises_e_thresh(self) -> None:
        manifest = make_manifest([{"sample_id": "S1", "vector": [1.0], "event_type": "e", "source_doc_id": "d"}], dim=1)
        for bad in (1.5, -0.01, "0.9"):
            with self.subTest(bad=bad):
                with self.assertRaises(BusinessError) as ctx:
                    analyze(manifest, {"seed": 1, "similarity_threshold": bad})
                self.assertEqual(ctx.exception.code, "E_THRESH")

    def test_missing_seed_raises_e_seed(self) -> None:
        manifest = make_manifest([{"sample_id": "S1", "vector": [1.0], "event_type": "e", "source_doc_id": "d"}], dim=1)
        for config in ({}, {"seed": None}, {"seed": ""}):
            with self.subTest(config=config):
                with self.assertRaises(BusinessError) as ctx:
                    analyze(manifest, config)
                self.assertEqual(ctx.exception.code, "E_SEED")

    def test_empty_label_and_dim_mismatch_skipped_not_abort(self) -> None:
        manifest = make_manifest(
            [
                {"sample_id": "S001", "vector": [1.0, 0.0], "event_type": "e_a", "source_doc_id": "D1"},
                {"sample_id": "S002", "vector": [1.0, 0.0], "event_type": "", "source_doc_id": "D1"},
                {"sample_id": "S003", "vector": [1.0], "event_type": "e_a", "source_doc_id": "D2"},
                {"sample_id": "S004", "vector": [1.0, "x"], "event_type": "e_a", "source_doc_id": "D3"},
            ],
            dim=2,
        )
        result = analyze(manifest, BASE_CONFIG)
        codes = {item["sample_id"]: item["reason_code"] for item in result["skipped_samples"]}
        self.assertEqual(codes["S002"], "E_LABEL")
        self.assertEqual(codes["S003"], "E_DIM")
        self.assertEqual(codes["S004"], "E_DIM")
        self.assertEqual(result["summary"]["valid_samples"], 1)
        self.assertEqual(result["summary"]["skipped_samples"], 3)


class WeightAndSamplingTests(unittest.TestCase):
    def test_cap_constraint_normalization_and_frequency(self) -> None:
        manifest = load_json(ROOT / "data" / "samples_claims.json")
        config = load_json(ROOT / "data" / "sampling_config.json")
        result = analyze(manifest, config)

        # 权重归一化总和为 1
        total_sampling = sum(row["sampling_weight"] for row in result["dedup_index"])
        self.assertAlmostEqual(total_sampling, 1.0, places=12)

        # 每个重复组回缩后总权重不超过同事件独立样本上限
        weight_by_id = {row["sample_id"]: row for row in result["weight_table"]}
        for summary in result["group_weight_summaries"]:
            group_rows = [
                row for row in result["weight_table"] if row["group_id"] == summary["group_id"]
            ]
            group_sum = sum(row["capped_weight"] for row in group_rows)
            cap = summary["cap_limit"]
            self.assertLessEqual(group_sum, cap + 1e-9, msg=summary["group_id"])
            if summary["group_size"] >= 2:
                # 演示数据中多样本组的原始总权重均超出上限，回缩后应贴紧上限
                self.assertAlmostEqual(group_sum, cap, places=8, msg=summary["group_id"])
                self.assertLess(summary["retraction_factor"], 1.0)

        # 剔除清单：每个冗余样本都显式列出且指向保留代表
        retained = {row["sample_id"] for row in result["dedup_index"]}
        self.assertEqual(len(result["removed_samples"]), result["summary"]["removed_samples"])
        for removed in result["removed_samples"]:
            self.assertIn(removed["representative_id"], retained)
            self.assertNotIn(removed["sample_id"], retained)

        # 采样方案结构与频次自洽
        plan = result["sampling_plan"]
        self.assertEqual(len(plan["batches"]), config["num_batches"])
        for batch in plan["batches"]:
            self.assertEqual(len(batch["sample_ids"]), config["batch_size"])
            self.assertTrue(all(sid in retained for sid in batch["sample_ids"]))
        self.assertEqual(sum(plan["sampling_frequency"].values()), plan["total_draws"])
        for batch in plan["batches"]:
            for sid in batch["sample_ids"]:
                self.assertGreaterEqual(plan["sampling_frequency"][sid], 1)

    def test_same_input_seed_byte_identical(self) -> None:
        manifest = load_json(ROOT / "data" / "samples_claims.json")
        config = load_json(ROOT / "data" / "sampling_config.json")
        r1 = analyze(manifest, config)
        r2 = analyze(manifest, config)
        self.assertEqual(canonical_dumps(r1["sampling_plan"]), canonical_dumps(r2["sampling_plan"]))
        self.assertEqual(canonical_dumps(r1), canonical_dumps(r2))

        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            export_result(r1, d1)
            export_result(r2, d2)
            for name in ("sampling_plan.json", "result.json", "dedup_index.csv"):
                self.assertEqual(
                    (Path(d1) / name).read_bytes(),
                    (Path(d2) / name).read_bytes(),
                    msg=name,
                )

    def test_different_seed_changes_plan(self) -> None:
        manifest = load_json(ROOT / "data" / "samples_claims.json")
        c1 = dict(load_json(ROOT / "data" / "sampling_config.json"))
        c2 = dict(c1, seed=c1["seed"] + 1)
        p1 = analyze(manifest, c1)["sampling_plan"]["plan_sha256"]
        p2 = analyze(manifest, c2)["sampling_plan"]["plan_sha256"]
        self.assertNotEqual(p1, p2)

    def test_demo_acceptance_numbers_and_highlights(self) -> None:
        manifest = load_json(ROOT / "data" / "samples_claims.json")
        config = load_json(ROOT / "data" / "sampling_config.json")
        result = analyze(manifest, config)
        s = result["summary"]
        self.assertEqual(s["valid_samples"], 41)
        self.assertEqual(s["skipped_samples"], 0)
        self.assertEqual(s["duplicate_group_count"], 9)
        self.assertEqual(s["independent_sample_count"], 1)
        self.assertEqual(s["retained_samples"], 10)
        self.assertEqual(s["removed_samples"], 31)
        # 事故大组：12 样本、3 来源、来源分布各 4
        acc = next(g for g in result["duplicate_groups"] if g["event_type"] == "accident_certificate")
        self.assertEqual(acc["sample_count"], 12)
        self.assertEqual(acc["source_doc_count"], 3)
        self.assertEqual([d["sample_count"] for d in acc["source_distribution"]], [4, 4, 4])
        # 同一来源始终同组（全局硬约束）
        source_to_group: dict[str, str] = {}
        source_ok = True
        for group in result["all_groups"]:
            for member in group["members"]:
                key = member["source_doc_id"]
                if key:
                    if key in source_to_group and source_to_group[key] != group["group_id"]:
                        source_ok = False
                    source_to_group[key] = group["group_id"]
        self.assertTrue(source_ok)
        highlights = result["comparison_report"]["highlights"]
        self.assertEqual(highlights["most_compressed_common_event"]["event_type"], "medical_invoice")
        self.assertIn(
            highlights["most_boosted_rare_event"]["event_type"],
            {"scene_photo_caption", "process_record"},
        )


class HttpServiceTests(unittest.TestCase):
    def test_analyze_endpoint_idempotent_and_error_codes(self) -> None:
        server: ThreadingHTTPServer = create_server("127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"

            with DIRECT_OPENER.open(f"{base}/healthz", timeout=5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(health["ok"])

            body = json.dumps(
                {
                    "manifest_path": "data/samples_claims.json",
                    "config_path": "data/sampling_config.json",
                }
            ).encode("utf-8")
            req1 = urllib.request.Request(
                f"{base}/api/v1/analyze", data=body, headers={"Content-Type": "application/json"}
            )
            with DIRECT_OPENER.open(req1, timeout=10) as resp:
                bytes1 = resp.read()
                replay1 = resp.headers.get("X-Idempotent-Replay")
            self.assertEqual(replay1, "false")

            req2 = urllib.request.Request(
                f"{base}/api/v1/analyze", data=body, headers={"Content-Type": "application/json"}
            )
            with DIRECT_OPENER.open(req2, timeout=10) as resp:
                bytes2 = resp.read()
                replay2 = resp.headers.get("X-Idempotent-Replay")
            self.assertEqual(bytes1, bytes2)
            self.assertEqual(replay2, "true")
            payload = json.loads(bytes2.decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["summary"]["retained_samples"], 10)

            # 错误码经 HTTP 分离返回
            bad_body = json.dumps(
                {"manifest_path": "data/samples_claims.json", "config_path": "data/config_bad_threshold.json"}
            ).encode("utf-8")
            bad_req = urllib.request.Request(
                f"{base}/api/v1/analyze", data=bad_body, headers={"Content-Type": "application/json"}
            )
            try:
                DIRECT_OPENER.open(bad_req, timeout=10)
                self.fail("应当返回 400")
            except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
                err = json.loads(exc.read().decode("utf-8"))
                exc.close()
                self.assertEqual(exc.code, 400)
                self.assertEqual(err["error_code"], "E_THRESH")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
