#!/usr/bin/env python3
"""重建内核回归测试（纯标准库断言，可直接 ``python3 tests/test_kernel.py``）。

覆盖：确定性生成、装载校验、全采精确退化、真值区间核对、缺口分类、
增量/全量一致、裁决约束与容量恒等式、SQLite 账目与过期标记。
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gsb_recon import config as C  # noqa: E402
from gsb_recon.generator import generate_all  # noqa: E402
from gsb_recon.incremental import compare_results, run_stream_replay  # noqa: E402
from gsb_recon.inputs import load_dataset  # noqa: E402
from gsb_recon.pipeline import run_full  # noqa: E402
from gsb_recon.storage import Ledger  # noqa: E402


def _build(tmp: Path):
    truth = generate_all(tmp, seed=C.SEED)
    ds = load_dataset(tmp)
    full = run_full(ds)
    return truth, ds, full


def test_generation_deterministic_and_counts():
    with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
        t1 = generate_all(d1)
        generate_all(d2)
        for name in ["terminals.csv", "sampling_config.csv", "events.csv",
                     "link_samples.csv", "topology.csv", "ground_truth.json"]:
            assert (Path(d1) / name).read_bytes() == (Path(d2) / name).read_bytes(), name
        assert len(t1["terminals"]) == 12
        assert len(t1["tasks"]) == 37
        assert len(t1["expected_conflicts"]) >= 3


def test_load_errors_captured():
    with tempfile.TemporaryDirectory() as tmp:
        truth, ds, _ = _build(Path(tmp))
        keys = {(e.source_file, e.terminal_id, e.level, e.code) for e in ds.load_errors}
        for inj in truth["injected_errors"]:
            assert (inj["source"], inj["terminal_id"], inj["level"], inj["code"]) in keys
        assert len(ds.load_errors) == len(truth["injected_errors"]) == 9
        assert all(e.field_name for e in ds.load_errors)


def test_exact_full_sampling_degeneration():
    with tempfile.TemporaryDirectory() as tmp:
        truth, _, full = _build(Path(tmp))
        for task_id in truth["scenario_design"]["exact_tasks"]:
            r = full["recon"][task_id]
            tt = truth["truth_totals"][task_id]["true_total"]
            assert r["exact_full_sampling"] is True
            assert r["estimate"] == tt == r["observed_total"]
            assert r["ci_low"] == r["ci_high"] == tt


def test_truth_counts_and_gaps():
    with tempfile.TemporaryDirectory() as tmp:
        truth, _, full = _build(Path(tmp))
        for task_id, tt in truth["truth_totals"].items():
            t = full["totals"][task_id]
            assert t["total_ci_low"] - 1e-6 <= tt["true_total"] <= t["total_ci_high"] + 1e-6, \
                task_id
        gap_index = {(g["gap_id"], g["level"]): g for g in full["gaps"]["gap_records"]}
        for tg in truth["gaps"]:
            k = gap_index[(tg["gap_id"], tg["level"])]
            assert k["gap_count_low"] - 1e-6 <= tg["true_events_in_gap"] <= k["gap_count_high"] + 1e-6
            assert k["unrecoverable_flag"] == (tg["unrecoverable"] > 0)
        for tid, lt in truth["link_truth"].items():
            got = sorted((s["start_min"], s["end_min"])
                         for s in full["link"]["segments"][tid] if s["state"] == "lost")
            exp = sorted((g["start_min"], g["end_min"]) for g in lt["lost_intervals"])
            assert got == exp, tid


def test_incremental_matches_full():
    with tempfile.TemporaryDirectory() as tmp:
        _, ds, full = _build(Path(tmp))
        inc = run_stream_replay(ds, full)
        cmp = compare_results(full, inc)
        assert cmp["consistent"] and cmp["mismatch_count"] == 0


def test_decisions_and_capacity():
    with tempfile.TemporaryDirectory() as tmp:
        _, ds, full = _build(Path(tmp))
        counts = full["decision_counts"]
        assert counts == {"retain": 26, "migrate": 9, "defer": 2}, counts
        ledger = {r["terminal_id"]: r for r in full["capacity_ledger"]}
        for tid, d in full["decisions"].items():
            if d["decision"] == "migrate":
                tgt = d["target_terminal"]
                assert tgt in ds.neighbors[d["terminal_id"]]
                assert d["level"] in ds.terminals[tgt]["supported_levels"]
                assert ledger[tgt]["within_capacity"]
                assert ledger[tgt]["final_used_units"] <= ds.terminals[tgt]["capacity_units"]
            if d["decision"] == "defer":
                assert not any(e["level_supported"] and e["observable_ok"]
                               and e["capacity_ok"] for e in d["candidate_evaluations"])
        for row in full["capacity_ledger"]:
            assert row["final_used_units"] == row["baseline_units"] \
                - row["migrated_out_units"] + row["migrated_in_units"]
            assert row["final_task_count"] == row["baseline_tasks"] \
                - row["migrated_out_tasks"] + row["migrated_in_tasks"]


def test_sqlite_ledger_and_staleness():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        truth, ds, full = _build(tmp)
        db = tmp / "accounts.sqlite3"
        ledger = Ledger(db, fresh=True)
        ledger.register_config(ds, note="test")
        ledger.insert_load_errors(ds)
        ledger.insert_normalized(full["norm_events"])
        ledger.insert_terminal_catalog(ds)
        ledger.upsert_full_result(ds, full)
        assert ledger.integrity_check(ds) == []
        assert ledger.current_digest() == ds.config_digest
        stale = ledger.mark_digest_stale(ds.config_digest, "config changed")
        assert stale == 74
        ledger.register_config(ds, note="same digest re-register")  # 仍为同一摘要
        conn = sqlite3.connect(str(db))
        n_stale = conn.execute(
            "SELECT COUNT(*) FROM estimate_accounts WHERE status='stale'").fetchone()[0]
        view_rows = conn.execute("SELECT COUNT(*) FROM v_terminal_observability").fetchone()[0]
        conn.close()
        ledger.close()
        assert n_stale == 37
        # 过期视图仍可查历史；当前摘要视图在没有新 current 版本时为 0（D1 已被置非 current）
        assert Path(db).exists()
        assert len(truth["expected_conflicts"]) == len(full["link"]["conflicts"])


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
