"""内核端到端行为测试：命中、精确失效、重建、淘汰、校验、重启持久化。"""

from __future__ import annotations

import json
import sqlite3
import unittest

from tests._helpers import build_sample_config, synthetic_query
from cache_freshness.kernel import CacheKernel
from cache_freshness.runner import load_event_file
from cache_freshness.retrieval import retrieve


class KernelFlowTests(unittest.TestCase):
    def setUp(self):
        self.cfg, self.tmp = build_sample_config(capacity=24)
        self.events_path = self.cfg["_paths"]["events"]
        self.manual_path = self.cfg["_paths"]["manual_events"]

    def test_hit_returns_same_result_as_direct_recall(self):
        with CacheKernel(self.cfg) as kernel:
            query = synthetic_query("T1", "zh", "en", "  气候  ", "2026-01-10T09:00:00+08:00")
            first = kernel.answer_query(query, run_id="test")
            self.assertEqual(first["decision"], "source")
            self.assertEqual(first["source_reason"], "cold_miss")
            second = kernel.answer_query(query, run_id="test")
            self.assertEqual(second["decision"], "hit")
            self.assertEqual(second["hit_count_after"], 1)
            self.assertEqual(
                [c["doc_id"] for c in second["candidates"]],
                [c["doc_id"] for c in first["candidates"]],
            )
            # 与直接回源计算逐篇一致
            direct = retrieve(
                "气候", "zh", "en", kernel.db.all_documents(),
                kernel.dictionary, self.cfg["retrieval"],
            )
            self.assertEqual(direct["candidate_doc_ids"], first["candidate_doc_ids"])
            for got, expected in zip(first["candidates"], direct["candidates"]):
                self.assertEqual(got["fused_score"], expected["fused_score"])
                self.assertEqual(got["route_scores"], expected["route_scores"])
                self.assertEqual(got["sources"], expected["sources"])

    def test_cache_keys_isolated_across_pairs(self):
        with CacheKernel(self.cfg) as kernel:
            q_ze = synthetic_query("T1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00")
            q_ez = synthetic_query("T2", "en", "zh", "climate", "2026-01-10T09:01:00+08:00")
            r1 = kernel.answer_query(q_ze, run_id="test")
            r2 = kernel.answer_query(q_ez, run_id="test")
            self.assertNotEqual(r1["cache_key"], r2["cache_key"])
            self.assertIsNotNone(kernel.db.get_entry(r1["cache_key"]))
            self.assertIsNotNone(kernel.db.get_entry(r2["cache_key"]))
            # 依赖索引可按文献号反查
            zh_climate = kernel.db.reverse_keys_by_doc("DOC-ZH-CLIMATE-01")
            self.assertIn(r1["cache_key"], {k["cache_key"] for k in zh_climate})
            en_climate = kernel.db.reverse_keys_by_doc("DOC-EN-CLIMATE-01")
            self.assertIn(r2["cache_key"], {k["cache_key"] for k in en_climate})

    def test_document_event_invalidates_only_dependent_keys(self):
        with CacheKernel(self.cfg) as kernel:
            q_zh_en_climate = synthetic_query(
                "T1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00"
            )
            q_en_zh_climate = synthetic_query(
                "T2", "en", "zh", "climate", "2026-01-10T09:01:00+08:00"
            )
            q_en_ja_climate = synthetic_query(
                "T3", "en", "ja", "climate", "2026-01-10T09:02:00+08:00"
            )
            q_zh_en_quantum = synthetic_query(
                "T4", "zh", "en", "量子", "2026-01-10T09:03:00+08:00"
            )
            r1 = kernel.answer_query(q_zh_en_climate, run_id="test")
            r2 = kernel.answer_query(q_en_zh_climate, run_id="test")
            r3 = kernel.answer_query(q_en_ja_climate, run_id="test")
            r4 = kernel.answer_query(q_zh_en_quantum, run_id="test")

            event = next(
                e for e in load_event_file(self.events_path)
                if e["event_id"] == "EVT-20260110-002"
            )
            summary = kernel.apply_event(event, run_id="test")
            self.assertEqual(
                set(summary["invalidated_keys"]),
                {r1["cache_key"], r2["cache_key"]},
            )
            self.assertEqual(set(summary["pairs"]), {"zh->en", "en->zh"})
            # 不依赖被修订文献的键保持有效并继续命中
            self.assertIsNotNone(kernel.db.get_entry(r3["cache_key"]))
            self.assertIsNotNone(kernel.db.get_entry(r4["cache_key"]))
            again_r3 = kernel.answer_query(q_en_ja_climate, run_id="test")
            self.assertEqual(again_r3["decision"], "hit")

            # 失效清单含原因、事件标识与语种对
            rows = kernel.db.invalidation_rows(event_id="EVT-20260110-002")
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertIn("EVT-20260110-002", row["event_id"])
                self.assertTrue(row["reason"])
                self.assertIn(row["pair"], {"zh->en", "en->zh"})

            # 被失效键再次查询完整回源，且读到文献版本 2
            rebuilt = kernel.answer_query(q_zh_en_climate, run_id="test")
            self.assertEqual(rebuilt["decision"], "source")
            self.assertEqual(rebuilt["source_reason"], "document_ingest")
            climate_doc = next(
                c for c in rebuilt["candidates"] if c["doc_id"] == "DOC-ZH-CLIMATE-01"
            )
            self.assertEqual(climate_doc["version"], 2)

    def test_index_rebuild_invalidates_by_index_version(self):
        with CacheKernel(self.cfg) as kernel:
            query = synthetic_query("T1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00")
            record = kernel.answer_query(query, run_id="test")
            self.assertTrue(record["cache_key"].startswith("ck:idx-v1-"))
            event = next(
                e for e in load_event_file(self.events_path)
                if e["event_id"] == "EVT-20260110-003"
            )
            summary = kernel.apply_event(event, run_id="test")
            self.assertIn(record["cache_key"], summary["invalidated_keys"])
            self.assertEqual(kernel.db.current_index_version(""), "idx-v2-20260110")
            self.assertEqual(
                kernel.db.reverse_keys_by_index_version("idx-v1-20260101"), []
            )
            rebuilt = kernel.answer_query(query, run_id="test")
            self.assertEqual(rebuilt["index_version"], "idx-v2-20260110")
            self.assertTrue(rebuilt["cache_key"].startswith("ck:idx-v2-"))
            self.assertEqual(rebuilt["decision"], "source")

    def test_eviction_lfu_lru_and_full_recompute(self):
        cfg, _ = build_sample_config(capacity=3)
        queries = [
            synthetic_query("T1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00"),
            synthetic_query("T2", "en", "zh", "quantum", "2026-01-10T09:01:00+08:00"),
            synthetic_query("T3", "zh", "ja", "电池", "2026-01-10T09:02:00+08:00"),
            synthetic_query("T4", "ja", "zh", "海洋", "2026-01-10T09:03:00+08:00"),
            synthetic_query("T5", "en", "ja", "virus", "2026-01-10T09:04:00+08:00"),
            synthetic_query("T6", "ja", "en", "机器人", "2026-01-10T09:05:00+08:00"),
        ]
        with CacheKernel(cfg) as kernel:
            first_key = None
            for index, query in enumerate(queries):
                record = kernel.answer_query(query, run_id="evict-test")
                if index == 0:
                    first_key = record["cache_key"]
                self.assertLessEqual(kernel.db.active_cache_count(), 3)
            self.assertEqual(kernel.db.active_cache_count(), 3)
            evictions = kernel.db.eviction_rows()
            self.assertEqual(len(evictions), 3)
            # 被淘汰键的依赖记录同步摘除
            self.assertEqual(kernel.db.reverse_lookup_all(first_key)["documents"], [])
            report = kernel.reconcile()
            self.assertTrue(report["passed"], report["categories"])

            # 被淘汰的键再次查询必须完整回源
            again = kernel.answer_query(
                synthetic_query("T1", "zh", "en", "气候", "2026-01-10T09:06:00+08:00"),
                run_id="evict-test",
            )
            self.assertEqual(again["decision"], "source")
            self.assertEqual(again["source_reason"], "capacity_lfu_lru")
            direct = retrieve(
                "气候", "zh", "en", kernel.db.all_documents(),
                kernel.dictionary, cfg["retrieval"],
            )
            self.assertEqual(again["candidate_doc_ids"], direct["candidate_doc_ids"])
            self.assertTrue(again["candidates"])

    def test_eviction_prefers_low_hit_then_oldest(self):
        cfg, _ = build_sample_config(capacity=2)
        with CacheKernel(cfg) as kernel:
            a = synthetic_query("T1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00")
            b = synthetic_query("T2", "en", "zh", "climate", "2026-01-10T09:03:00+08:00")
            c = synthetic_query("T3", "zh", "ja", "电池", "2026-01-10T09:04:00+08:00")
            ra = kernel.answer_query(a, run_id="lfu")
            kernel.answer_query(a, run_id="lfu")  # 第二次命中，hit_count=1
            rb = kernel.answer_query(b, run_id="lfu")
            rc = kernel.answer_query(c, run_id="lfu")
            active = {row["cache_key"] for row in kernel.db.list_active_entries()}
            self.assertIn(ra["cache_key"], active)
            self.assertIn(rc["cache_key"], active)
            self.assertNotIn(rb["cache_key"], active)

    def test_reconcile_detects_orphan_gap_and_version_mismatch(self):
        with CacheKernel(self.cfg) as kernel:
            q1 = synthetic_query("T1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00")
            q2 = synthetic_query("T2", "en", "zh", "quantum", "2026-01-10T09:01:00+08:00")
            q3 = synthetic_query("T3", "zh", "ja", "电池", "2026-01-10T09:02:00+08:00")
            r1 = kernel.answer_query(q1, run_id="recon")
            r2 = kernel.answer_query(q2, run_id="recon")
            kernel.answer_query(q3, run_id="recon")
            key_gap = r1["cache_key"]
            key_version = r2["cache_key"]
            gap_doc = r1["candidate_doc_ids"][0]
            version_doc = r2["candidate_doc_ids"][0]
            original_version_doc = next(
                c["version"] for c in r2["candidates"] if c["doc_id"] == version_doc
            )
            db_path = kernel.db.path

        # 直接篡改 SQLite：漏记一条文献依赖、插入孤儿依赖、抬高文献版本。
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                "DELETE FROM dep_key_doc WHERE cache_key=? AND doc_id=?",
                (key_gap, gap_doc),
            )
            conn.execute(
                "INSERT INTO dep_key_index(cache_key, index_version) VALUES(?, ?)",
                ("CK-ORPHAN-TAMPER", "idx-orphan"),
            )
            conn.execute(
                "UPDATE documents SET version=999 WHERE doc_id=?", (version_doc,)
            )
            conn.commit()
        finally:
            conn.close()

        with CacheKernel(self.cfg) as kernel:
            report = kernel.reconcile()
            cats = report["categories"]
            self.assertGreaterEqual(cats["orphan_dependency"]["count"], 1)
            self.assertEqual(cats["orphan_dependency"]["first_key"], "CK-ORPHAN-TAMPER")
            self.assertGreaterEqual(cats["missing_doc_dependency"]["count"], 1)
            self.assertIn(key_gap, cats["missing_doc_dependency"]["keys"])
            self.assertGreaterEqual(cats["doc_version_mismatch"]["count"], 1)
            self.assertIn(key_version, cats["doc_version_mismatch"]["keys"])
            self.assertNotIn(key_gap, {row["cache_key"] for row in kernel.db.list_active_entries()})

            # 恢复元数据版本后再次校验应完全吻合；被重建的查询结果正确。
            kernel.db.conn.execute(
                "UPDATE documents SET version=? WHERE doc_id=?",
                (original_version_doc, version_doc),
            )
            kernel.db.conn.commit()
            clean = kernel.reconcile()
            self.assertTrue(clean["passed"], clean["categories"])
            rebuilt = kernel.answer_query(q1, run_id="recon-after")
            self.assertEqual(rebuilt["decision"], "source")
            direct = retrieve(
                "气候", "zh", "en", kernel.db.all_documents(),
                kernel.dictionary, self.cfg["retrieval"],
            )
            self.assertEqual(rebuilt["candidate_doc_ids"], direct["candidate_doc_ids"])

    def test_restart_persistence_and_manual_event(self):
        q_quantum = synthetic_query(
            "T1", "en", "zh", "quantum", "2026-01-10T13:19:00+08:00"
        )
        with CacheKernel(self.cfg) as kernel:
            record = kernel.answer_query(q_quantum, run_id="before-restart")
            key = record["cache_key"]
            self.assertIn(
                key, {k["cache_key"] for k in kernel.db.reverse_keys_by_doc("DOC-EN-QUANTUM-01")}
            )

        # 模拟进程重启：新连接打开同一 SQLite，依赖反查仍准确。
        with CacheKernel(self.cfg) as restarted:
            lookup = restarted.reverse_lookup(doc_id="DOC-EN-QUANTUM-01")
            self.assertIn(key, {k["cache_key"] for k in lookup["keys"]})
            manual_event = next(
                e for e in load_event_file(self.manual_path)
                if e["event_id"] == "EVT-MANUAL-001"
            )
            summary = restarted.apply_event(manual_event, run_id="restart-apply")
            self.assertIn(key, summary["invalidated_keys"])
            self.assertEqual(
                restarted.db.reverse_keys_by_doc("DOC-EN-QUANTUM-01"), []
            )

        # 再次重启后查询：完整回源并读到手工事件写入的版本 3。
        with CacheKernel(self.cfg) as kernel2:
            rebuilt = kernel2.answer_query(q_quantum, run_id="after-restart")
            self.assertEqual(rebuilt["decision"], "source")
            self.assertEqual(rebuilt["source_reason"], "document_ingest")
            quantum = next(
                c for c in rebuilt["candidates"] if c["doc_id"] == "DOC-EN-QUANTUM-01"
            )
            self.assertEqual(quantum["version"], 3)
            rows = kernel2.db.invalidation_rows(event_id="EVT-MANUAL-001")
            self.assertTrue(rows and all(r["event_id"] == "EVT-MANUAL-001" for r in rows))


if __name__ == "__main__":
    unittest.main()
