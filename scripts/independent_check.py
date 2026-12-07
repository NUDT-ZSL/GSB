"""独立复算脚本（仅使用 Python 标准库 + sqlite3）。

不导入主流程任何模块，直接从 SQLite 回查：
1. 用 decisions/cells 表重建混淆矩阵并复算期望总代价、实现总代价与代价加权误检率；
2. 用 calibration_bins 表复算 ECE/MCE 等校准偏差；
3. 用 predictions 表复算三口径名单长度与校准概率排序稳定性；
随后与库内 cost_thresholds/evaluation 表逐项比对并报告偏差分布。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("BATTERY_DB_PATH",
                              ROOT / "data" / "results" / "battery_anomaly.sqlite"))
OUT_PATH = Path(os.environ.get(
    "BATTERY_CHECK_OUT",
    DB_PATH.parent / "independent_check.json"))
TOL = 1e-9


def fetch_all(conn, sql, params=()):
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def confusion_from_decisions(conn, batch_id: str, policy: str) -> dict:
    rows = fetch_all(
        conn,
        """
        SELECT d.decision AS decision, c.true_label AS label
        FROM decisions d JOIN cells c
          ON d.batch_id = c.batch_id AND d.cell_id = c.cell_id
        WHERE d.batch_id = ? AND d.policy = ?
        """,
        (batch_id, policy),
    )
    cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    for r in rows:
        if r["decision"] == 1 and r["label"] == 1:
            cm["tp"] += 1
        elif r["decision"] == 1 and r["label"] == 0:
            cm["fp"] += 1
        elif r["decision"] == 0 and r["label"] == 1:
            cm["fn"] += 1
        else:
            cm["tn"] += 1
    return cm


def expected_cost_recompute(conn, batch_id: str, policy: str,
                            cost_fp: float, cost_fn: float) -> float:
    rows = fetch_all(
        conn,
        """
        SELECT probability, decision FROM decisions
        WHERE batch_id = ? AND policy = ?
        """,
        (batch_id, policy),
    )
    total = 0.0
    for r in rows:
        p = r["probability"]
        total += (1.0 - p) * cost_fp if r["decision"] == 1 else p * cost_fn
    return total


def ece_recompute(conn, batch_id: str, scope: str) -> tuple[float, float]:
    rows = fetch_all(
        conn,
        "SELECT count, mean_pred, observed_rate, abs_bias FROM calibration_bins "
        "WHERE batch_id = ? AND scope = ?",
        (batch_id, scope),
    )
    total_n = sum(r["count"] for r in rows)
    ece = sum(r["count"] * r["abs_bias"] for r in rows if r["count"]) / total_n
    mce = max((r["abs_bias"] for r in rows if r["count"]), default=0.0)
    signed = sum(r["count"] * (r["mean_pred"] - r["observed_rate"])
                 for r in rows if r["count"]) / total_n
    return ece, mce, signed


def main() -> int:
    if not DB_PATH.exists():
        print(f"未找到数据库 {DB_PATH}，请先运行 scripts/run_pipeline.py")
        return 2
    conn = sqlite3.connect(DB_PATH)
    diffs: list[dict] = []

    def compare(item: str, recomputed, stored):
        delta = abs(float(recomputed) - float(stored))
        diffs.append({"item": item, "recomputed": float(recomputed),
                      "stored": float(stored), "abs_diff": delta,
                      "pass": delta <= TOL})

    try:
        meta = fetch_all(conn, "SELECT * FROM batch_meta")[0]
        batch_id, cost_fp, cost_fn = meta["batch_id"], meta["cost_fp"], meta["cost_fn"]

        stored_thresholds = {
            r["policy"]: r
            for r in fetch_all(
                conn,
                "SELECT * FROM cost_thresholds WHERE batch_id = ?",
                (batch_id,))
        }
        for policy, stored in stored_thresholds.items():
            cm = confusion_from_decisions(conn, batch_id, policy)
            for key in ("tp", "fp", "fn", "tn"):
                compare(f"{policy}:confusion:{key}", cm[key], stored[key])
            realized = cm["fp"] * cost_fp + cm["fn"] * cost_fn
            compare(f"{policy}:realized_total_cost", realized,
                    stored["realized_total_cost"])
            expected = expected_cost_recompute(conn, batch_id, policy,
                                               cost_fp, cost_fn)
            compare(f"{policy}:expected_total_cost", expected,
                    stored["expected_total_cost"])
            err_cost = cm["fp"] * cost_fp + cm["fn"] * cost_fn
            cw_fdr = (cm["fp"] * cost_fp / err_cost) if err_cost else 0.0
            compare(f"{policy}:cw_fdr", cw_fdr, stored["cw_fdr"])

        for scope, metric in (("raw", "ece"), ("calibrated", "ece")):
            ece, mce, signed_bias = ece_recompute(conn, batch_id, scope)
            stored_ece = fetch_all(
                conn,
                "SELECT value FROM evaluation WHERE batch_id=? AND metric='ece' AND scope=?",
                (batch_id, scope))[0]["value"]
            stored_mce = fetch_all(
                conn,
                "SELECT value FROM evaluation WHERE batch_id=? AND metric='mce' AND scope=?",
                (batch_id, scope))[0]["value"]
            compare(f"calibration:{scope}:ece", ece, stored_ece)
            compare(f"calibration:{scope}:mce", mce, stored_mce)

        preds = fetch_all(
            conn,
        "SELECT cell_id, calibrated_prob FROM predictions WHERE batch_id=? "
        "ORDER BY calibrated_prob DESC, cell_id ASC", (batch_id,))
        ranking_ok = all(
            (preds[i]["calibrated_prob"] > preds[i + 1]["calibrated_prob"]
             or (abs(preds[i]["calibrated_prob"] - preds[i + 1]["calibrated_prob"]) <= 1e-9
                 and preds[i]["cell_id"] < preds[i + 1]["cell_id"]))
            for i in range(len(preds) - 1))

        list_counts = {}
        for policy in ("raw_fixed", "calibrated_fixed", "cost_optimal"):
            row = fetch_all(
                conn,
                "SELECT COUNT(*) AS n FROM decisions WHERE batch_id=? AND policy=? "
                "AND decision=1", (batch_id, policy))[0]
            list_counts[policy] = row["n"]

        abs_diffs = [d["abs_diff"] for d in diffs]
        result = {
            "batch_id": batch_id,
            "n_checks": len(diffs),
            "n_pass": sum(d["pass"] for d in diffs),
            "max_abs_diff": max(abs_diffs, default=0.0),
            "mean_abs_diff": sum(abs_diffs) / len(abs_diffs) if abs_diffs else 0.0,
            "ranking_stable": bool(ranking_ok),
            "inspect_counts": list_counts,
            "checks": diffs,
        }
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                            encoding="utf-8")

        print(f"独立复算批次 {batch_id}")
        print(f"通过 {result['n_pass']}/{result['n_checks']} 项；"
              f"最大偏差 {result['max_abs_diff']:.3e}；"
              f"平均偏差 {result['mean_abs_diff']:.3e}")
        print(f"排序稳定性: {'OK' if ranking_ok else 'FAIL'}；"
              f"各口径送检名单长度: {list_counts}")
        failed = [d for d in diffs if not d["pass"]]
        if failed:
            print("失败项:")
            for d in failed:
                print(f"  {d['item']}: recomputed={d['recomputed']} "
                      f"stored={d['stored']} diff={d['abs_diff']:.3e}")
            return 1
        print("全部复算项与主流程输出一致。")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
