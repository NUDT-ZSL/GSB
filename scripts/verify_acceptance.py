#!/usr/bin/env python3
"""缓存新鲜度裁决内核 —— 端到端验收脚本（仅标准库）。

在临时目录中用固定种子重新生成样本，并通过命令行完成：

1. 全回源基准时间线（含 events.json + 手工 events_manual.json）；
2. 带缓存内核时间线（独立 SQLite），逐查询与基准比对文献号集合/排序；
3. 入库/重建事件的精确失效范围断言与失效清单字段核对；
4. 新进程重启后依赖反查、手工事件失效与回源重建；
5. 小容量淘汰、依赖同步摘除与淘汰后完整回源；
6. 篡改 SQLite 后载入校验的三类不一致检测与修复；
7. 运行 tests/ 下的 unittest 套件。

结果写入 ``output/acceptance_report.json``，全部通过时退出码 0，否则 1。
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cache_freshness.compare import compare_records  # noqa: E402
from cache_freshness.config import load_config  # noqa: E402
from cache_freshness.kernel import CacheKernel  # noqa: E402
from cache_freshness.storage import Database  # noqa: E402
from cache_freshness.retrieval import retrieve  # noqa: E402

CHECKS: list[dict] = []


def check(name: str, condition: bool, detail: object = "") -> bool:
    serializable = detail
    if not isinstance(detail, (str, int, float, bool, type(None))):
        serializable = json.loads(json.dumps(detail, ensure_ascii=False, default=str))
    CHECKS.append({"name": name, "passed": bool(condition), "detail": serializable})
    print(f"[{'PASS' if condition else 'FAIL'}] {name}"
          + (f" :: {detail}" if detail and not condition else ""))
    return bool(condition)


def write_config(path: Path, *, capacity: int, db_name: str = "kernel.db") -> Path:
    config = {
        "seed": 20261204,
        "format_version": 1,
        "paths": {
            "sample_dir": "sample",
            "queries": "sample/queries.jsonl",
            "followup_queries": "sample/queries_followup.jsonl",
            "documents": "sample/documents.json",
            "events": "sample/events.json",
            "manual_events": "sample/events_manual.json",
            "dictionary_dir": "sample/dicts",
            "database": f"data/{db_name}",
            "output_dir": "output",
        },
        "index": {"initial_version": "idx-v1-20260101"},
        "cache": {"capacity": capacity, "eviction_policy": "lfu_then_lru"},
        "retrieval": {
            "title_weight": 3.0,
            "abstract_weight": 1.0,
            "source_route_weight": 1.0,
            "translation_route_weight": 1.0,
            "candidate_limit": 20,
            "score_round_digits": 6,
        },
        "generation": {
            "query_count": 64,
            "concept_count": 15,
            "languages": ["zh", "en", "ja"],
            "pairs": [
                "zh->en", "en->zh", "zh->ja", "ja->zh", "en->ja", "ja->en",
                "zh->zh", "en->en", "ja->ja",
            ],
        },
    }
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def run_cli(config_path: Path, args: list[str], *, check_rc: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "cache_freshness.cli", "--config", str(config_path), *args],
        cwd=str(ROOT), env=env, text=True, capture_output=True,
    )
    if check_rc and proc.returncode != 0:
        print("STDOUT:\n", proc.stdout[-3000:])
        print("STDERR:\n", proc.stderr[-3000:])
        raise AssertionError(f"CLI 失败: {' '.join(args)} rc={proc.returncode}")
    return proc


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="cfk-acceptance-"))
    print(f"验收临时工作区: {tmp}")
    cfg_path = write_config(tmp / "config.json", capacity=200)
    cfg = load_config(cfg_path)
    sample = tmp / "sample"
    out = tmp / "output"
    db_path = tmp / "data" / "kernel.db"
    events_main = sample / "events.json"
    events_manual = sample / "events_manual.json"

    # 1. 生成样本 -----------------------------------------------------------
    run_cli(cfg_path, ["generate"])
    manifest = load_json(sample / "manifest.json")
    check("固定种子生成样本（64 查询/48 文献/3 事件/2 手工事件/3 词典）",
          manifest["counts"]["queries"] == 64
          and manifest["counts"]["documents"] == 48
          and manifest["counts"]["events"] == 3
          and manifest["counts"]["manual_events"] == 2
          and manifest["counts"]["dictionaries"] == 3,
          manifest["counts"])
    check("手工事件样例文件存在且带手工标记",
          events_manual.is_file() and load_json(events_manual).get("_hand_edited") is True)

    # 2. 全回源基准时间线（主事件 + 手工事件） ------------------------------
    baseline_path = out / "baseline.json"
    run_cli(cfg_path, ["baseline", "--timeline",
                       "--events", str(events_main), str(events_manual),
                       "--output", str(baseline_path)])
    baseline = load_json(baseline_path)
    check("全回源基准覆盖 64 条查询且全部 source",
          baseline["total_queries"] == 64
          and baseline["counts"]["source"] == 64
          and all(r["source_reason"] == "full_source_baseline" for r in baseline["records"]),
          baseline["counts"])

    # 3. 带缓存内核时间线 ---------------------------------------------------
    run_path = out / "run.json"
    run_cli(cfg_path, ["run", "--timeline",
                       "--events", str(events_main), str(events_manual),
                       "--reset-db", "--output", str(run_path)])
    actual = load_json(run_path)
    check("缓存运行产生命中与回源两类判定",
          actual["counts"]["hit"] > 0 and actual["counts"]["source"] > 0,
          actual["counts"])
    check("缓存与依赖索引启动校验通过",
          actual["reconcile"] is not None and actual["reconcile"]["passed"] is True,
          actual["reconcile"])

    # 4. 逐篇比对基准 -------------------------------------------------------
    comparison = compare_records(baseline, actual)
    check("每查询文献号集合与排序位置与全回源基准完全一致",
          comparison["passed"] and comparison["mismatch_queries"] == 0,
          {"mismatch": comparison["mismatch_queries"],
           "first": comparison["first_mismatch"]})
    cmp_cli = run_cli(cfg_path, ["compare", "--baseline", str(baseline_path),
                                 "--actual", str(run_path),
                                 "--output", str(out / "comparison.json"), "--strict"])
    check("compare CLI --strict 退出码 0", cmp_cli.returncode == 0)

    # 5. 失效范围精确性与账本自洽 -------------------------------------------
    db = Database(db_path)
    try:
        inv_rows = db.invalidation_rows()
        check("失效清单非空且每行含原因/事件标识/语种对/键",
              len(inv_rows) > 0
              and all(r["reason"] and r["event_id"] and r["pair"]
                      and r["cache_key"] and r["invalidated_at"] for r in inv_rows),
              {"rows": len(inv_rows)})

        records_by_key: dict[str, list[dict]] = {}
        for record in actual["records"]:
            records_by_key.setdefault(record["cache_key"], []).append(record)

        def keys_for_event(event_id: str) -> set[str]:
            return {r["cache_key"] for r in inv_rows if r["event_id"] == event_id}

        climate_keys = keys_for_event("EVT-20260110-002")
        check("文献修订事件失效键都确实依赖 DOC-ZH-CLIMATE-01",
              len(climate_keys) >= 1 and all(
                  any("DOC-ZH-CLIMATE-01" in rec["candidate_doc_ids"]
                      for rec in records_by_key.get(key, []))
                  for key in climate_keys),
              sorted(climate_keys))
        check("气候修订事件影响语种对不超出含中文文献的语种对",
              {r["pair"] for r in inv_rows if r["event_id"] == "EVT-20260110-002"}
              <= {"zh->en", "en->zh", "zh->ja", "zh->zh", "ja->zh"},
              sorted({r["pair"] for r in inv_rows if r["event_id"] == "EVT-20260110-002"}))

        rebuild_keys = keys_for_event("EVT-20260110-003")
        rebuild_pairs = {r["pair"] for r in inv_rows if r["event_id"] == "EVT-20260110-003"}
        check("索引重建按旧索引版本失效全部旧键且覆盖全部 9 个语种对",
              len(rebuild_keys) >= 9 and len(rebuild_pairs) == 9
              and all(r["index_version"] == "idx-v1-20260101"
                      for r in inv_rows if r["event_id"] == "EVT-20260110-003"),
              {"keys": len(rebuild_keys), "pairs": sorted(rebuild_pairs)})
        check("重建后旧索引版本反向查找为空",
              db.reverse_keys_by_index_version("idx-v1-20260101") == [])

        manual_new_doc = next(e for e in actual["events_applied"]
                              if e["event_id"] == "EVT-MANUAL-002")
        check("新增文献事件无既有依赖时失效 0 键（范围精确）",
              manual_new_doc["invalidated_keys"] == [], manual_new_doc)
        manual_q = keys_for_event("EVT-MANUAL-001")
        check("手工修订事件失效键均依赖 DOC-EN-QUANTUM-01",
              len(manual_q) >= 1 and all(
                  any("DOC-EN-QUANTUM-01" in rec["candidate_doc_ids"]
                      for rec in records_by_key.get(key, []))
                  for key in manual_q),
              sorted(manual_q))

        later_hits = [r for r in actual["records"]
                      if r["decision"] == "hit" and r["queried_at"] >= "2026-01-10T12:00"]
        check("重建后新索引版本查询继续命中未失效缓存", len(later_hits) >= 5,
              {"later_hits": len(later_hits)})

        orphan_doc = db.conn.execute(
            "SELECT COUNT(*) FROM dep_key_doc d WHERE NOT EXISTS ("
            "SELECT 1 FROM cache_entries c WHERE c.cache_key=d.cache_key "
            "AND c.status='active')"
        ).fetchone()[0]
        orphan_idx = db.conn.execute(
            "SELECT COUNT(*) FROM dep_key_index d WHERE NOT EXISTS ("
            "SELECT 1 FROM cache_entries c WHERE c.cache_key=d.cache_key "
            "AND c.status='active')"
        ).fetchone()[0]
        unregistered = db.conn.execute(
            "SELECT COUNT(*) FROM cache_entries c WHERE c.status='active' "
            "AND NOT EXISTS (SELECT 1 FROM dep_key_index d WHERE d.cache_key=c.cache_key)"
        ).fetchone()[0]
        check("SQLite 缓存与依赖索引完全自洽（无悬空/漏登记）",
              orphan_doc == 0 and orphan_idx == 0 and unregistered == 0,
              {"orphan_doc": orphan_doc, "orphan_index": orphan_idx,
               "unregistered": unregistered})
    finally:
        db.close()

    # 6. 重启后依赖反查 + 手工事件失效（独立小库，走新进程 CLI） --------------
    restart_path = write_config(tmp / "config_restart.json", capacity=200, db_name="restart.db")
    cfg_restart = load_config(restart_path)
    q_quantum = {"query_id": "R1", "seq": 1,
                 "query_at": "2026-01-10T13:19:00+08:00",
                 "src_lang": "en", "tgt_lang": "zh", "raw_query": "quantum"}
    with CacheKernel(cfg_restart) as kernel:
        rec = kernel.answer_query(q_quantum, run_id="restart-seed")
        restart_key = rec["cache_key"]
    deps_before = out / "deps_restart_before.json"
    run_cli(restart_path, ["deps", "--doc", "DOC-EN-QUANTUM-01", "--output", str(deps_before)])
    before_doc = load_json(deps_before)
    check("新进程重启后按文献号反查到持久化缓存键",
          any(k["cache_key"] == restart_key for k in before_doc["keys"]),
          {"key": restart_key, "keys": [k["cache_key"] for k in before_doc["keys"]]})

    manual_apply_out = out / "manual_restart_apply.json"
    run_cli(restart_path, ["apply-events", "--events", str(events_manual),
                           "--output", str(manual_apply_out)])
    manual_apply = load_json(manual_apply_out)
    check("重启进程应用手工事件并失效目标键",
          manual_apply["total_invalidated_keys"] >= 1
          and any(s["event_id"] == "EVT-MANUAL-001" and restart_key in s["invalidated_keys"]
                  for s in manual_apply["summaries"]),
          manual_apply["total_invalidated_keys"])
    deps_after = out / "deps_restart_after.json"
    run_cli(restart_path, ["deps", "--doc", "DOC-EN-QUANTUM-01", "--output", str(deps_after)])
    after_doc = load_json(deps_after)
    check("失效后按文献号反查为空（依赖记录同步摘除）", after_doc["keys"] == [])
    recon_restart = out / "recon_restart.json"
    run_cli(restart_path, ["reconcile", "--output", str(recon_restart)])
    recon_doc = load_json(recon_restart)
    check("重启后载入校验全部吻合", recon_doc["passed"] is True, recon_doc["categories"])

    with CacheKernel(cfg_restart) as kernel:
        rebuilt = kernel.answer_query(q_quantum, run_id="restart-verify")
        quantum = next(c for c in rebuilt["candidates"] if c["doc_id"] == "DOC-EN-QUANTUM-01")
        direct = retrieve("quantum", "en", "zh", kernel.db.all_documents(),
                          kernel.dictionary, cfg_restart["retrieval"])
        check("重启失效后查询完整回源并读到手工事件版本 3，结果与直接重算一致",
              rebuilt["decision"] == "source"
              and rebuilt["source_reason"] == "document_ingest"
              and quantum["version"] == 3
              and rebuilt["candidate_doc_ids"] == direct["candidate_doc_ids"],
              {"reason": rebuilt["source_reason"], "version": quantum["version"],
               "ids": rebuilt["candidate_doc_ids"]})

    # 7. 容量淘汰（capacity=3） ---------------------------------------------
    evict_path = write_config(tmp / "config_evict.json", capacity=3, db_name="evict.db")
    cfg_evict = load_config(evict_path)
    evict_queries = [
        ("E1", "zh", "en", "气候", "2026-01-10T09:00:00+08:00"),
        ("E2", "en", "zh", "quantum", "2026-01-10T09:01:00+08:00"),
        ("E3", "zh", "ja", "电池", "2026-01-10T09:02:00+08:00"),
        ("E4", "ja", "zh", "海洋", "2026-01-10T09:03:00+08:00"),
        ("E5", "en", "ja", "virus", "2026-01-10T09:04:00+08:00"),
        ("E6", "ja", "en", "机器人", "2026-01-10T09:05:00+08:00"),
    ]
    with CacheKernel(cfg_evict) as kernel:
        first_key = None
        for qid, src, tgt, raw, at in evict_queries:
            record = kernel.answer_query(
                {"query_id": qid, "seq": int(qid[1:]), "query_at": at,
                 "src_lang": src, "tgt_lang": tgt, "raw_query": raw},
                run_id="evict-accept",
            )
            if qid == "E1":
                first_key = record["cache_key"]
            assert kernel.db.active_cache_count() <= 3
        count_after = kernel.db.active_cache_count()
        evictions = kernel.db.eviction_rows()
        dep_left = kernel.db.reverse_lookup_all(first_key)["documents"]
        recon_evict = kernel.reconcile()
        again = kernel.answer_query(
            {"query_id": "E1", "seq": 1, "query_at": "2026-01-10T09:06:00+08:00",
             "src_lang": "zh", "tgt_lang": "en", "raw_query": "气候"},
            run_id="evict-accept",
        )
        direct_evict = retrieve("气候", "zh", "en", kernel.db.all_documents(),
                                kernel.dictionary, cfg_evict["retrieval"])
    check("容量超过 3 时按命中次数/最近命中淘汰且活动条目恒不超过容量",
          count_after == 3 and len(evictions) == 3,
          {"active": count_after, "evictions": len(evictions)})
    check("淘汰时同步摘除依赖索引记录且校验吻合",
          dep_left == [] and recon_evict["passed"] is True)
    check("被淘汰键再次查询完整回源（非残缺结果）且与直接重算一致",
          again["decision"] == "source"
          and again["source_reason"] == "capacity_lfu_lru"
          and again["candidate_doc_ids"] == direct_evict["candidate_doc_ids"]
          and len(again["candidates"]) == len(direct_evict["candidates"]),
          {"reason": again["source_reason"], "ids": again["candidate_doc_ids"]})

    # 8. 篡改校验三类不一致 --------------------------------------------------
    tamper_path = write_config(tmp / "config_tamper.json", capacity=200, db_name="tamper.db")
    cfg_tamper = load_config(tamper_path)
    with CacheKernel(cfg_tamper) as kernel:
        r1 = kernel.answer_query(
            {"query_id": "T1", "seq": 1, "query_at": "2026-01-10T09:00:00+08:00",
             "src_lang": "zh", "tgt_lang": "en", "raw_query": "气候"}, run_id="tamper")
        r2 = kernel.answer_query(
            {"query_id": "T2", "seq": 2, "query_at": "2026-01-10T09:01:00+08:00",
             "src_lang": "en", "tgt_lang": "zh", "raw_query": "quantum"}, run_id="tamper")
        key_gap, gap_doc = r1["cache_key"], r1["candidate_doc_ids"][0]
        key_ver, ver_doc = r2["cache_key"], r2["candidate_doc_ids"][0]
        original_ver = next(c["version"] for c in r2["candidates"] if c["doc_id"] == ver_doc)
        tamper_db = kernel.db.path
    conn = sqlite3.connect(str(tamper_db))
    try:
        conn.execute("DELETE FROM dep_key_doc WHERE cache_key=? AND doc_id=?",
                     (key_gap, gap_doc))
        conn.execute("INSERT INTO dep_key_index(cache_key, index_version) VALUES(?, ?)",
                     ("CK-ORPHAN-ACCEPT", "idx-orphan"))
        conn.execute("UPDATE documents SET version=999 WHERE doc_id=?", (ver_doc,))
        conn.commit()
    finally:
        conn.close()
    with CacheKernel(cfg_tamper) as kernel:
        tamper_report = kernel.reconcile()
        cats = tamper_report["categories"]
        check("校验报告-依赖索引多余键（缓存缺失）",
              cats["orphan_dependency"]["count"] >= 1
              and cats["orphan_dependency"]["first_key"] == "CK-ORPHAN-ACCEPT",
              cats["orphan_dependency"])
        check("校验报告-依赖索引漏记文献号",
              cats["missing_doc_dependency"]["count"] >= 1
              and key_gap in cats["missing_doc_dependency"]["keys"],
              cats["missing_doc_dependency"])
        check("校验报告-文献版本与元数据不符",
              cats["doc_version_mismatch"]["count"] >= 1
              and key_ver in cats["doc_version_mismatch"]["keys"],
              cats["doc_version_mismatch"])
        kernel.db.conn.execute("UPDATE documents SET version=? WHERE doc_id=?",
                               (original_ver, ver_doc))
        kernel.db.conn.commit()
        clean_report = kernel.reconcile()
        check("不一致键被认定失效并清除，复检全部吻合", clean_report["passed"] is True)

    # 9. 单元测试套件 -------------------------------------------------------
    test_proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
        cwd=str(ROOT), text=True, capture_output=True,
        env={**os.environ, "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")},
    )
    check("unittest 套件全部通过", test_proc.returncode == 0,
          (test_proc.stderr or test_proc.stdout)[-800:])

    # 汇总落盘 --------------------------------------------------------------
    passed = all(c["passed"] for c in CHECKS)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "workspace": str(tmp),
        "passed": passed,
        "total_checks": len(CHECKS),
        "passed_checks": sum(1 for c in CHECKS if c["passed"]),
        "comparison": {
            "total_queries": comparison["total_queries"],
            "mismatch_queries": comparison["mismatch_queries"],
            "first_mismatch": comparison["first_mismatch"],
        },
        "checks": CHECKS,
    }
    report_path = ROOT / "output" / "acceptance_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    artifacts_path = ROOT / "artifacts" / "acceptance_report.json"
    artifacts_path.parent.mkdir(parents=True, exist_ok=True)
    artifacts_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    print(f"\n验收报告: {report_path}")
    print(f"验收报告(artifacts): {artifacts_path}")
    print(f"结果: {report['passed_checks']}/{report['total_checks']} 项通过 -> "
          f"{'ACCEPTED' if passed else 'REJECTED'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
